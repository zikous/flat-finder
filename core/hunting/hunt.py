"""One hunt: find the areas to search, scan every portal there, and appraise listings as they arrive.

Scanning and appraising run at the same time: the first page of results is being judged while the next
pages load. Every portal and area is scanned concurrently; the per-site limits keep that polite.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable

from pydantic import BaseModel

from core.appraisal.appraisals import Appraisals
from core.appraisal.appraiser import Appraiser
from core.appraisal.facts import Budget, FactSheet, Learner
from core.appraisal.reading import Reader
from core.appraisal.verdict import Appraisal
from core.market.listing import Listing, Listings
from core.market.portal import Portal, ScanFilters
from core.places.geo import Geo
from core.places.travel import ESTIMATE, STREET_DETOUR, Travel
from core.wishlist.criteria import criteria_for
from core.wishlist.search import Search
from core.wishlist.wishlist import Destination, Wishlist
from infra.db import Database, now
from infra.events import EventBus
from infra.http import Blocked, Broken, Gone

MAX_AREAS = int(os.environ.get("FLAT_FINDER_MAX_AREAS", "10"))  # areas scanned per hunt
MIN_PRICE_DROP = 25


class HuntOutcome(BaseModel):
    search_id: int
    new_matches: list[str] = []
    price_drops: list[tuple[str, int, int]] = []  # (listing key, old rent, new rent)
    portals: dict[str, dict] = {}
    seen: int = 0


def reach_km(destination: Destination) -> float:
    """How far from a destination a home could be and still pass its limit."""
    stretch = 1 + destination.tolerance_pct / 100
    if destination.max_km:
        return destination.max_km * stretch
    speed, overhead = ESTIMATE[destination.mode]
    return max(1.0, (destination.max_minutes * stretch - overhead) / 60 * speed / STREET_DETOUR * 1.3)


class Hunter:
    def __init__(
        self,
        db: Database,
        events: EventBus,
        listings: Listings,
        appraisals: Appraisals,
        portals: list[Portal],
        geo: Geo,
        travel: Travel,
        reader: Reader,
    ):
        self.db = db
        self.events = events
        self.listings = listings
        self.appraisals = appraisals
        self.portals = portals
        self.geo = geo
        self.travel = travel
        self.reader = reader

    async def areas(self, wishlist: Wishlist) -> list[str]:
        """The areas to scan (postcode districts in the UK), closest to what matters first, interleaved by place."""
        groups: list[list[str]] = []
        included = [z for z in wishlist.zones if z.geometry and not z.avoid]
        if included:
            groups = [await self.geo.search_areas_in(zone.geometry) for zone in included]
        else:
            for destination in wishlist.destinations:
                if destination.reach:  # the real area reachable in time
                    groups.append(await self.geo.search_areas_in(destination.reach))
                elif destination.point:
                    radius = reach_km(destination) if (destination.max_km or destination.max_minutes) else 3
                    groups.append(await self.geo.search_areas_near(destination.point, radius))
        ordered: list[str] = []
        for rank in range(max((len(g) for g in groups), default=0)):
            for group in groups:
                if rank < len(group) and group[rank] not in ordered:
                    ordered.append(group[rank])
        return ordered[:MAX_AREAS]

    async def hunt(self, search: Search, report: Callable[[dict], None]) -> HuntOutcome:
        wishlist = search.wishlist
        if wishlist is None:
            raise ValueError("This search is not ready: answer the open questions first")
        started_at, started = now(), time.monotonic()
        outcome = HuntOutcome(search_id=search.id)
        verdicts: dict[str, str] = {}  # listing key -> verdict in this hunt
        progress = {"stage": "areas", "areas": [], "portals": {}, "current": None, "eta_seconds": None}

        def publish() -> None:
            progress["facts"] = dict(learner.counts)
            progress["checked"] = dict(appraiser.counts)
            progress["budget"] = {"pages": budget.details, "readings": budget.readings}
            progress["assistant_problem"] = budget.assistant_down
            progress["matches"] = sum(verdict == "match" for verdict in verdicts.values())
            progress["maybes"] = sum(verdict == "maybe" for verdict in verdicts.values())
            done = appraiser.counts["finished"] + appraiser.counts["rejected"]
            waiting = appraiser.counts["seen"] - done
            elapsed = time.monotonic() - started
            progress["eta_seconds"] = (
                round(elapsed / done * waiting) if done and progress["stage"] == "checking" else None
            )
            report(progress)

        criteria = criteria_for(wishlist, search.country)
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

        areas = await self.areas(wishlist)
        filters = ScanFilters(
            max_rent=round(wishlist.budget.max * (1 + wishlist.budget.tolerance_pct / 100)),
            min_rent=wishlist.budget.min,
            min_bedrooms=wishlist.bedrooms.min,
            max_bedrooms=wishlist.bedrooms.max,
            homes=wishlist.wants_homes(),
            rooms=wishlist.rooms,
        )
        portals = [portal for portal in self.portals if portal.supports(filters)]
        progress["areas"] = areas
        progress["stage"] = "scanning"
        for portal in portals:
            progress["portals"][portal.name] = {
                "label": portal.label,
                "status": "scanning",
                "found": 0,
                "areas_done": 0,
                "areas_total": len(areas),
                "complete": True,  # every area read to its last page, so a home missing from it has gone
                "failed": 0,
                "blocked": False,
                "message": "",
            }
        publish()

        async def scan(portal: Portal, outcode: str) -> None:
            state = progress["portals"][portal.name]
            reached_end = False
            try:
                async for page in portal.scan(filters, outcode):
                    for found in page.listings:
                        listing, old_rent = self.listings.save(found)
                        outcome.seen += 1
                        if old_rent and listing.rent_pcm and old_rent - listing.rent_pcm >= MIN_PRICE_DROP:
                            outcome.price_drops.append((listing.key, old_rent, listing.rent_pcm))
                        await appraiser.add(listing)
                    state["found"] += len(page.listings)
                    reached_end = page.last
                    publish()
            except (Blocked, Broken, Gone) as error:
                state["failed"] += 1
                state["message"] = str(error)
                state["blocked"] = state["blocked"] or isinstance(error, Blocked)
            state["complete"] = state["complete"] and reached_end
            state["areas_done"] += 1
            if state["areas_done"] == state["areas_total"]:
                everything_failed = state["failed"] == state["areas_total"]
                state["status"] = ("blocked" if state["blocked"] else "problem") if everything_failed else "done"
            publish()

        async def scan_everything() -> None:
            await asyncio.gather(*(scan(portal, outcode) for portal in portals for outcode in areas))
            progress["stage"] = "checking"
            appraiser.arrivals_done()
            publish()

        await asyncio.gather(scan_everything(), appraiser.run())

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
            search.country,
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
            criteria_for(search.wishlist, search.country),
            learner,
            search.threshold,
            finished,
            shortlist=10**6,
            on_work=working_on,
        )
        await appraiser.add(listing)
        appraiser.arrivals_done()
        await appraiser.run()

        appraisal = latest[-1]
        self.db.commit()
        return appraisal


def card(listing: Listing, appraisal: Appraisal, position=None) -> dict:
    """The small version of a result, used for live updates and lists."""
    place = position or listing.place
    point = place.point if place else None
    return {
        "key": listing.key,
        "portal": listing.portal,
        "url": listing.url,
        "title": listing.title,
        "address": listing.address,
        "rent_pcm": listing.rent_pcm,
        "bedrooms": listing.bedrooms,
        "photos": [photo.url for photo in listing.photos if photo.kind == "photo"],
        "point": point.model_dump() if point else None,
        "verdict": appraisal.verdict,
        "score": appraisal.score,
        "headline": appraisal.headline,
        "complete": appraisal.complete,
        "travel": [j.reason for j in appraisal.judgements if j.group == "location" and j.outcome != "unknown"][:2],
        "caveats": appraisal.caveats[:2],
    }
