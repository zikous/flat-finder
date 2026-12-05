"""One hunt: find the areas to search, scan every portal there, and appraise listings as they arrive.

Scanning and appraising run at the same time: the first page of results is being judged while the next
pages load. Every portal and area is scanned concurrently; the per-site limits keep that polite.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from aiostream import pipe, stream
from pydantic import BaseModel

from homes.duplicates import Duplicates
from homes.listings import Listing, Listings
from hunt.areas import search_areas
from hunt.scanning import portal_progress, scan_area
from hunt.sources.portal import CITYWIDE, Portal, ScanFilters
from live.events import EventBus
from places.geo import Geo
from places.travel import Travel
from ranking.appraisals import Appraisals
from ranking.appraiser import Appraiser
from ranking.cards import card
from ranking.criteria import criteria_for
from ranking.evidence import Budget, FactSheet, Learner
from ranking.reading import Reader
from ranking.verdict import Appraisal
from searches.saved import Search
from storage.database import Database, now

MIN_PRICE_DROP = 25
SETTLE_PAGES = 25  # pages opened just to tell two listings apart, so the appraiser keeps most of its budget
SETTLING = 4  # listings being stored and compared (and perhaps opened) at once


class HuntOutcome(BaseModel):
    search_id: int
    new_matches: list[str] = []
    price_drops: list[tuple[str, int, int]] = []  # (listing key, old rent, new rent)
    portals: dict[str, dict] = {}
    seen: int = 0
    copies: int = 0  # homes met again under another listing (another portal, or relisted): appraised once


class Hunter:
    def __init__(
        self,
        db: Database,
        events: EventBus,
        listings: Listings,
        appraisals: Appraisals,
        duplicates: Duplicates,
        portals: list[Portal],
        geo: Geo,
        travel: Travel,
        reader: Reader,
    ):
        self.db = db
        self.events = events
        self.listings = listings
        self.appraisals = appraisals
        self.duplicates = duplicates
        self.portals = portals
        self.geo = geo
        self.travel = travel
        self.reader = reader

    async def hunt(self, search: Search, report: Callable[[dict], None]) -> HuntOutcome:
        wishlist = search.wishlist
        if wishlist is None:
            raise ValueError("This search is not ready: answer the open questions first")
        started_at, started = now(), time.monotonic()
        outcome = HuntOutcome(search_id=search.id)
        verdicts: dict[str, str] = {}  # listing key -> verdict in this hunt
        appraised_homes: set[str] = set()  # one listing of each home is appraised, however many there are of it
        progress = {"stage": "areas", "areas": [], "portals": {}, "current": None, "eta_seconds": None}

        def publish() -> None:
            progress["facts"] = dict(learner.counts)
            progress["checked"] = dict(appraiser.counts)
            progress["budget"] = {"pages": budget.details, "readings": budget.readings}
            progress["assistant_problem"] = budget.assistant_down
            progress["copies"] = outcome.copies
            progress["matches"] = sum(verdict == "match" for verdict in verdicts.values())
            progress["maybes"] = sum(verdict == "maybe" for verdict in verdicts.values())
            done = appraiser.counts["finished"] + appraiser.counts["rejected"]
            waiting = appraiser.counts["seen"] - done
            elapsed = time.monotonic() - started
            progress["eta_seconds"] = (
                round(elapsed / done * waiting) if done and progress["stage"] == "checking" else None
            )
            report(progress)

        criteria = criteria_for(wishlist)
        budget = Budget()
        learner = self._learner(search, budget)

        async def finished(listing: Listing, appraisal: Appraisal, sheet: FactSheet) -> None:
            previous = self.appraisals.save(search.id, listing, appraisal)
            if appraisal.verdict == "match" and previous != "match" and appraisal.complete:
                outcome.new_matches.append(listing.key)
            verdicts[listing.key] = appraisal.verdict
            if appraisal.verdict != "reject":
                self.events.publish(
                    "hunt.listing",
                    {"search_id": search.id, "card": card(listing, appraisal, sheet.known.get("position"))},
                )
            publish()

        def working_on(listing: Listing, fact: str) -> None:
            progress["current"] = {"title": listing.title or listing.address, "fact": fact.split(":", 1)[0]}
            publish()

        appraiser = Appraiser(criteria, learner, search.threshold, finished, on_work=working_on)
        publish()

        areas = await search_areas(self.geo, wishlist)
        filters = ScanFilters(
            max_rent=round((wishlist.budget.max or 0) * (1 + wishlist.budget.tolerance_pct / 100)),
            min_rent=wishlist.budget.min,
            min_bedrooms=wishlist.bedrooms.min,
            max_bedrooms=wishlist.bedrooms.max,
            homes=wishlist.wants_homes(),
            rooms=wishlist.rooms,
        )
        portals = [portal for portal in self.portals if portal.city == wishlist.city and portal.supports(filters)]
        scanned = {portal.name: [CITYWIDE] if portal.citywide else areas for portal in portals}
        progress["areas"] = areas
        progress["stage"] = "scanning"
        progress["portals"] = {p.name: portal_progress(p, scanned[p.name]) for p in portals}
        publish()

        detail_pages_left = SETTLE_PAGES

        async def settle(found: Listing) -> tuple[Listing, int | None]:
            listing, old_rent = self.listings.save(found)
            nonlocal detail_pages_left
            if detail_pages_left > 0 and not listing.detailed and self.duplicates.unsure(listing):
                detail_pages_left -= 1
                listing = await learner.open_page(listing) or listing
            return listing, old_rent

        async def appraise_arrivals() -> None:
            listings = stream.merge(
                *(
                    scan_area(portal, area, filters, progress["portals"][portal.name], publish)
                    for portal in portals
                    for area in scanned[portal.name]
                )
            )
            settled = listings | pipe.map(settle, task_limit=SETTLING)
            async with settled.stream() as arrivals:
                async for listing, old_rent in arrivals:
                    outcome.seen += 1
                    if old_rent and listing.rent_pcm and old_rent - listing.rent_pcm >= MIN_PRICE_DROP:
                        outcome.price_drops.append((listing.key, old_rent, listing.rent_pcm))
                    home = self.duplicates.original_of(listing.key)
                    if home in appraised_homes:
                        outcome.copies += 1
                        self.appraisals.touch(search.id, listing.key)  # still listed, so not "taken down"
                        continue
                    appraised_homes.add(home)
                    await appraiser.add(listing)
            progress["stage"] = "checking"
            appraiser.arrivals_done()
            publish()

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(appraise_arrivals())
            tasks.create_task(appraiser.run())

        for name, state in progress["portals"].items():
            if state["complete"] and state["status"] == "done":
                self.appraisals.mark_removed(search.id, name, started_at)
        outcome.portals = progress["portals"]
        progress["stage"] = "done"
        progress["current"] = None
        publish()
        self.db.commit()
        return outcome

    def _learner(self, search: Search, budget: Budget) -> Learner:
        assert search.wishlist is not None
        return Learner(
            self.db,
            self.listings,
            {portal.name: portal for portal in self.portals},
            self.geo,
            self.travel,
            self.reader,
            search.wishlist.destinations,
            search.wishlist.wishes,
            self.appraisals.taste(search.id),
            budget,
        )

    async def check(self, search: Search, listing: Listing, report: Callable[[dict], None]) -> Appraisal:
        """Appraise one listing completely: its own page, travel times and the assistant's reading."""
        if search.wishlist is None:
            raise ValueError("This search is not ready: answer the open questions first")
        budget = Budget(details=1, readings=2)
        learner = self._learner(search, budget)
        progress: dict = {"stage": "checking", "current": None}
        latest: list[Appraisal] = []

        def publish() -> None:
            progress["facts"] = dict(learner.counts)
            progress["checked"] = dict(appraiser.counts)
            report(progress)

        async def finished(found: Listing, appraisal: Appraisal, sheet: FactSheet) -> None:
            self.appraisals.save(search.id, found, appraisal)
            latest.append(appraisal)
            self.events.publish(
                "hunt.listing", {"search_id": search.id, "card": card(found, appraisal, sheet.known.get("position"))}
            )
            publish()

        def working_on(found: Listing, fact: str) -> None:
            progress["current"] = {"title": found.title or found.address, "fact": fact.split(":", 1)[0]}
            publish()

        appraiser = Appraiser(
            criteria_for(search.wishlist), learner, search.threshold, finished, shortlist=10**6, on_work=working_on
        )
        await appraiser.add(listing)
        appraiser.arrivals_done()
        await appraiser.run()

        appraisal = latest[-1]
        self.db.commit()
        return appraisal
