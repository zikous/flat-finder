"""One hunt: find the areas to search, scan every portal there, and appraise listings as they arrive.

Scanning and appraising run at the same time: the first page of results is being judged while the next
pages load. Every portal and area is scanned concurrently; the per-site limits keep that polite.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

from aiostream import pipe, stream
from pydantic import BaseModel

from db import Database, now
from events import EventBus
from fetching import Blocked, Broken, Gone
from homes.duplicates import Duplicates
from homes.listings import Listing, Listings
from hunt.queue import Job, Jobs, Report
from hunt.sources.portal import Portal, ScanFilters
from places.geo import Geo
from places.travel import ESTIMATE, STREET_DETOUR, Travel
from ranking.appraisals import Appraisals
from ranking.appraiser import Appraiser
from ranking.criteria import criteria_for
from ranking.evidence import Budget, FactSheet, Learner
from ranking.reading import Reader
from ranking.results import card
from ranking.verdict import Appraisal
from searches.saved import NotFound, Search, Searches
from searches.wishlist import DEFAULT_NEAR_KM, Destination, Wishlist

MIN_PRICE_DROP = 25
SETTLE_PAGES = 25  # pages opened just to tell two listings apart, so the appraiser keeps most of its budget
SETTLING = 4  # listings being stored and compared (and perhaps opened) at once


def _working_on(progress: dict, publish: Callable[[], None]) -> Callable[[Listing, str], None]:
    """A reporter that says which listing is being worked on and which kind of fact is being learnt."""

    def working_on(listing: Listing, fact: str) -> None:
        progress["current"] = {"title": listing.title or listing.address, "fact": fact.split(":", 1)[0]}
        publish()

    return working_on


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
        """Search every portal in the planned areas and appraise what turns up."""
        if search.wishlist is None:
            raise ValueError("This search is not ready: answer the open questions first")
        return await _Hunt(self, search, search.wishlist, report).run()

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

        appraiser = Appraiser(
            criteria_for(search.wishlist),
            learner,
            search.threshold,
            finished,
            shortlist=10**6,
            on_work=_working_on(progress, publish),
        )
        await appraiser.add(listing)
        appraiser.arrivals_done()
        await appraiser.run()

        appraisal = latest[-1]
        self.db.commit()
        return appraisal


class _Hunt:
    """The state of one running hunt: what is being scanned, what has been judged, what to tell the web app."""

    def __init__(self, hunter: Hunter, search: Search, wishlist: Wishlist, report: Callable[[dict], None]):
        self.hunter = hunter
        self.search = search
        self.wishlist = wishlist
        self.report = report

        self.started_at, self.started = now(), time.monotonic()
        self.outcome = HuntOutcome(search_id=search.id)
        self.verdicts: dict[str, str] = {}  # listing key -> verdict in this hunt
        self.appraised_homes: set[str] = set()  # one listing of each home is appraised, however many copies exist
        self.settle_pages_left = SETTLE_PAGES
        self.progress: dict = {"stage": "areas", "areas": [], "portals": {}, "current": None, "eta_seconds": None}

        self.budget = Budget()
        self.learner = hunter._learner(search, self.budget)
        self.appraiser = Appraiser(
            criteria_for(wishlist),
            self.learner,
            search.threshold,
            self.finished,
            on_work=_working_on(self.progress, self.publish),
        )

    async def run(self) -> HuntOutcome:
        self.publish()
        areas = await search_areas(self.hunter.geo, self.wishlist)
        filters = self._filters()
        portals = [portal for portal in self.hunter.portals if portal.supports(filters)]
        self.progress.update(
            stage="scanning",
            areas=areas,
            portals={portal.name: portal_progress(portal, areas) for portal in portals},
        )
        self.publish()

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self.appraise_arrivals(portals, areas, filters))
            tasks.create_task(self.appraiser.run())

        # A portal read to its last page in every area no longer lists the homes it did not return.
        for name, state in self.progress["portals"].items():
            if state["complete"] and state["status"] == "done":
                self.hunter.appraisals.mark_removed(self.search.id, name, self.started_at)
        self.outcome.portals = self.progress["portals"]
        self.progress.update(stage="done", current=None)
        self.publish()
        self.hunter.db.commit()
        return self.outcome

    def _filters(self) -> ScanFilters:
        wishlist = self.wishlist
        return ScanFilters(
            max_rent=round((wishlist.budget.max or 0) * (1 + wishlist.budget.tolerance_pct / 100)),
            min_rent=wishlist.budget.min,
            min_bedrooms=wishlist.bedrooms.min,
            max_bedrooms=wishlist.bedrooms.max,
            homes=wishlist.wants_homes(),
            rooms=wishlist.rooms,
        )

    async def appraise_arrivals(self, portals: list[Portal], areas: list[str], filters: ScanFilters) -> None:
        """Appraise each listing as soon as a portal page delivers it, skipping copies of homes already seen."""
        scans = [
            scan_area(portal, outcode, filters, self.progress["portals"][portal.name], self.publish)
            for portal in portals
            for outcode in areas
        ]
        settled = stream.merge(*scans) | pipe.map(self.settle, task_limit=SETTLING)
        async with settled.stream() as arrivals:
            async for listing, old_rent in arrivals:
                self.outcome.seen += 1
                if old_rent and listing.rent_pcm and old_rent - listing.rent_pcm >= MIN_PRICE_DROP:
                    self.outcome.price_drops.append((listing.key, old_rent, listing.rent_pcm))

                home = self.hunter.duplicates.original_of(listing.key)
                if home in self.appraised_homes:
                    self.outcome.copies += 1
                    self.hunter.appraisals.touch(self.search.id, listing.key)  # still listed, so not "taken down"
                    continue
                self.appraised_homes.add(home)
                await self.appraiser.add(listing)
        self.progress["stage"] = "checking"
        self.appraiser.arrivals_done()
        self.publish()

    async def settle(self, found: Listing) -> tuple[Listing, int | None]:
        """Store a listing and compare it with what is known. If it may be a copy but the text cannot tell, open its
        page (a limited number of times, so the appraiser keeps most of its page budget)."""
        listing, old_rent = self.hunter.listings.save(found)
        if self.settle_pages_left > 0 and not listing.detailed and self.hunter.duplicates.unsure(listing):
            self.settle_pages_left -= 1
            listing = await self.learner.open_page(listing) or listing
        return listing, old_rent

    async def finished(self, listing: Listing, appraisal: Appraisal, sheet: FactSheet) -> None:
        previous = self.hunter.appraisals.save(self.search.id, listing, appraisal)
        if appraisal.verdict == "match" and previous != "match" and appraisal.complete:
            self.outcome.new_matches.append(listing.key)
        self.verdicts[listing.key] = appraisal.verdict
        if appraisal.verdict != "reject":
            self.hunter.events.publish(
                "hunt.listing",
                {"search_id": self.search.id, "card": card(listing, appraisal, sheet.known.get("position"))},
            )
        self.publish()

    def publish(self) -> None:
        progress, counts = self.progress, self.appraiser.counts
        progress["facts"] = dict(self.learner.counts)
        progress["checked"] = dict(counts)
        progress["budget"] = {"pages": self.budget.details, "readings": self.budget.readings}
        progress["assistant_problem"] = self.budget.assistant_down
        progress["copies"] = self.outcome.copies
        progress["matches"] = sum(verdict == "match" for verdict in self.verdicts.values())
        progress["maybes"] = sum(verdict == "maybe" for verdict in self.verdicts.values())

        done = counts["finished"] + counts["rejected"]
        waiting = counts["seen"] - done
        elapsed = time.monotonic() - self.started
        checking = progress["stage"] == "checking"
        progress["eta_seconds"] = round(elapsed / done * waiting) if done and checking else None
        self.report(progress)


# --- Scanning the portals ---


def portal_progress(portal: Portal, areas: list[str]) -> dict:
    return {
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


async def scan_area(
    portal: Portal, outcode: str, filters: ScanFilters, state: dict, publish: Callable[[], None]
) -> AsyncIterator[Listing]:
    reached_end = False
    try:
        async for page in portal.scan(filters, outcode):
            for found in page.listings:
                yield found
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


MAX_AREAS = int(os.environ.get("FLAT_FINDER_MAX_AREAS", "10"))  # postcode districts scanned per hunt


# --- Planning the areas to search ---


def reach_km(destination: Destination) -> float:
    """How far from a destination a home could be and still pass its limit."""
    stretch = 1 + destination.tolerance_pct / 100
    if destination.max_km:
        return destination.max_km * stretch
    speed, overhead = ESTIMATE[destination.mode]
    return max(1.0, ((destination.max_minutes or 0) * stretch - overhead) / 60 * speed / STREET_DETOUR * 1.3)


async def search_areas(geo: Geo, wishlist: Wishlist) -> list[str]:
    """Postcode districts to scan, closest to what matters first, interleaved between destinations."""
    groups: list[list[str]] = []
    included = [z for z in wishlist.zones if z.geometry and not z.avoid]
    if included:
        groups = [await geo.outcodes_in(zone.geometry) for zone in included if zone.geometry]
    else:
        for destination in wishlist.destinations:
            if destination.reach:  # the real area reachable in time
                groups.append(await geo.outcodes_in(destination.reach))
            elif destination.point:
                radius = reach_km(destination) if (destination.max_km or destination.max_minutes) else DEFAULT_NEAR_KM
                groups.append(await geo.outcodes_near(destination.point, radius))
    ordered: list[str] = []
    for rank in range(max((len(g) for g in groups), default=0)):
        for group in groups:
            if rank < len(group) and group[rank] not in ordered:
                ordered.append(group[rank])
    return ordered[:MAX_AREAS]


# --- Hunts and checks as background jobs ---


@dataclass
class HuntJobs:
    jobs: Jobs
    hunter: Hunter
    searches: Searches
    listings: Listings

    def __post_init__(self) -> None:
        self.jobs.handle("hunt", self._run_hunt)
        self.jobs.handle("check_listing", self._run_check)

    def start_hunt(self, search_id: int) -> dict:
        """Search the portals and appraise what they offer. Returns the job; follow it with wait_for_job."""
        search = self.searches.get(search_id)
        if not search.ready:
            raise ValueError("Answer the open questions first: this search can't be hunted yet")
        return self.jobs.enqueue("hunt", {"search_id": search_id}, dedupe_key=f"hunt:{search_id}").model_dump()

    def cancel_hunt(self, search_id: int) -> bool:
        job = self.jobs.latest(f"hunt:{search_id}")
        return bool(job) and self.jobs.cancel(job.id)

    async def wait_for_job(self, job_id: int, wait: float = 0) -> dict:
        """A job's status and progress; with `wait`, waits up to that many seconds for it to finish."""
        job = await self.jobs.wait(job_id, min(wait, 60)) if wait else self.jobs.get(job_id)
        if job is None:
            raise NotFound(f"Job {job_id} does not exist")
        return job.model_dump()

    def check_now(self, search_id: int, key: str) -> dict:
        """Fully check one listing (its page, travel times and the assistant's reading), whatever its rank."""
        return self.jobs.enqueue(
            "check_listing", {"search_id": search_id, "key": key}, dedupe_key=f"check:{search_id}:{key}"
        ).model_dump()

    async def _run_hunt(self, job: Job, report: Report) -> dict:
        search = self.searches.get(job.payload["search_id"])
        outcome = await self.hunter.hunt(search, report)
        return outcome.model_dump()

    async def _run_check(self, job: Job, report: Report) -> dict:
        search = self.searches.get(job.payload["search_id"])
        listing = self.listings.get(job.payload["key"])
        if listing is None:
            raise NotFound("That listing is not stored any more")
        appraisal = await self.hunter.check(search, listing, report)
        return {"verdict": appraisal.verdict, "score": appraisal.score}
