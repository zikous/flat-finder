"""One hunt: plan the areas, read every portal in them, and appraise each listing as soon as it arrives.

Reading and appraising happen at the same time: the first page of results is being judged while the next pages
load. Every portal and area is read concurrently; the per-site limits in `fetching` keep that polite.

    Hunter     the services a hunt uses, and the two things it can do: `hunt` a whole search, `check` one listing
    Hunt       one running hunt: its progress, what it has judged, what it tells the web app
    Scan       the portals being read, area by area
    Progress   what the web app is shown while it runs
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Literal

from aiostream import pipe, stream
from pydantic import BaseModel

from db import now
from events import EventBus
from fetching import Blocked, Broken, Gone
from homes.duplicates import Duplicates
from homes.listings import Listing, Listings
from hunt.queue import Job, Jobs, Report
from hunt.sources.portal import Portal, ScanFilters
from places.geo import Geo
from places.travel import ESTIMATE, STREET_DETOUR
from ranking.appraisal import Appraisal
from ranking.appraiser import Appraiser
from ranking.criteria import criteria_for
from ranking.dossier import Allowance, Dossier, Fact, Investigator, Toolbox
from ranking.results import Appraisals, card
from searches.saved import NotFound, Search, Searches
from searches.wishlist import DEFAULT_NEAR_KM, Destination, Wishlist

MAX_AREAS = int(os.environ.get("FLAT_FINDER_MAX_AREAS", "10"))  # postcode districts read per hunt
MIN_PRICE_DROP = 25
OPENINGS_TO_TELL_APART = 25  # pages opened only to tell two listings apart, so the appraiser keeps most of its pages
COMPARING = 4  # listings being stored and compared (and perhaps opened) at once


# --- What the web app is shown ---


class PortalProgress(BaseModel):
    label: str
    areas_total: int
    status: Literal["scanning", "done", "blocked", "problem"] = "scanning"
    found: int = 0
    areas_done: int = 0
    complete: bool = True  # every area read to its last page, so a home missing from it has gone
    failed: int = 0
    blocked: bool = False
    message: str = ""


class Progress(BaseModel):
    stage: Literal["areas", "scanning", "checking", "done"] = "areas"
    areas: list[str] = []
    portals: dict[str, PortalProgress] = {}
    current: dict | None = None  # the listing being worked on and the kind of fact being found out
    eta_seconds: int | None = None
    facts: dict[str, int] = {}
    checked: dict[str, int] = {}
    budget: dict[str, int] = {}
    assistant_problem: str | None = None
    copies: int = 0
    matches: int = 0
    maybes: int = 0


class HuntOutcome(BaseModel):
    search_id: int
    new_matches: list[str] = []
    price_drops: list[tuple[str, int, int]] = []  # (listing key, old rent, new rent)
    portals: dict[str, dict] = {}
    seen: int = 0
    copies: int = 0  # homes met again under another listing (another portal, or relisted): appraised once


# --- The hunter ---


@dataclass
class Hunter:
    tools: Toolbox
    events: EventBus
    appraisals: Appraisals
    duplicates: Duplicates

    async def hunt(self, search: Search, report: Callable[[dict], None]) -> HuntOutcome:
        """Read every portal in the planned areas and appraise what turns up."""
        return await Hunt(self, search, report).run()

    async def check(self, search: Search, listing: Listing, report: Callable[[dict], None]) -> Appraisal:
        """Appraise one listing completely: its own page, travel times and the assistant's reading."""
        return await Hunt(self, search, report, Allowance(pages=1, readings=2), alone=True).check(listing)


class Hunt:
    def __init__(
        self,
        hunter: Hunter,
        search: Search,
        report: Callable[[dict], None],
        allowance: Allowance | None = None,
        alone: bool = False,  # one listing checked on request, not a whole search
    ):
        if search.wishlist is None:
            raise ValueError("This search is not ready: answer the open questions first")
        self.hunter, self.search, self.wishlist, self.report, self.alone = (
            hunter,
            search,
            search.wishlist,
            report,
            alone,
        )
        self.started_at, self.started = now(), time.monotonic()
        self.progress = Progress()
        self.outcome = HuntOutcome(search_id=search.id)
        self.verdicts: dict[str, str] = {}
        self.appraised: list[Appraisal] = []
        self.homes: set[str] = set()  # one listing of each home is appraised, however many copies of it exist
        self.openings_left = OPENINGS_TO_TELL_APART
        self.allowance = allowance or Allowance()

        taste = hunter.appraisals.taste(search.id)
        self.investigator = Investigator(hunter.tools, self.wishlist, taste, self.allowance)
        self.appraiser = Appraiser(
            criteria_for(self.wishlist),
            self.investigator,
            search.threshold,
            self.finished,
            on_working=self.working_on,
            shortlist=10**6 if alone else 30,
        )

    # --- a whole search ---

    async def run(self) -> HuntOutcome:
        self.publish()
        areas = await plan_areas(self.hunter.tools.geo, self.wishlist)
        filters = self.filters()
        portals = [p for p in self.hunter.tools.portals.values() if p.supports(filters)]
        scan = Scan(portals, areas, filters, self.progress, self.publish)
        self.progress.stage = "scanning"
        self.progress.areas = areas
        self.publish()

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self.appraise_arrivals(scan))
            tasks.create_task(self.appraiser.run())

        for name, state in self.progress.portals.items():  # a portal read to its end no longer lists what it skipped
            if state.complete and state.status == "done":
                self.hunter.appraisals.mark_removed(self.search.id, name, self.started_at)
        self.outcome.portals = {name: state.model_dump() for name, state in self.progress.portals.items()}
        self.progress.stage, self.progress.current = "done", None
        self.publish()
        self.hunter.tools.db.commit()
        return self.outcome

    def filters(self) -> ScanFilters:
        wishlist = self.wishlist
        return ScanFilters(
            max_rent=round((wishlist.budget.max or 0) * (1 + wishlist.budget.tolerance_pct / 100)),
            min_rent=wishlist.budget.min,
            min_bedrooms=wishlist.bedrooms.min,
            max_bedrooms=wishlist.bedrooms.max,
            homes=wishlist.wants_homes(),
            rooms=wishlist.rooms,
        )

    async def appraise_arrivals(self, scan: Scan) -> None:
        """Appraise each listing as it arrives, leaving out copies of homes already seen."""
        arrivals = scan.listings() | pipe.map(self.compare, task_limit=COMPARING)
        async with arrivals.stream() as stream_of_listings:
            async for listing, old_rent in stream_of_listings:
                self.outcome.seen += 1
                if old_rent and listing.rent_pcm and old_rent - listing.rent_pcm >= MIN_PRICE_DROP:
                    self.outcome.price_drops.append((listing.key, old_rent, listing.rent_pcm))
                home = self.hunter.duplicates.original_of(listing.key)
                if home in self.homes:
                    self.outcome.copies += 1
                    self.hunter.appraisals.touch(self.search.id, listing.key)  # still listed, so not "taken down"
                    continue
                self.homes.add(home)
                await self.appraiser.add(listing)
        self.progress.stage = "checking"
        self.appraiser.arrivals_done()
        self.publish()

    async def compare(self, found: Listing) -> tuple[Listing, int | None]:
        """Store a listing and compare it with what is known. If it may be a copy but its text cannot tell, open its
        page (a limited number of times)."""
        listing, old_rent = self.hunter.tools.listings.save(found)
        if self.openings_left > 0 and not listing.detailed and self.hunter.duplicates.unsure(listing):
            self.openings_left -= 1
            listing = await self.investigator.open_page(listing) or listing
        return listing, old_rent

    # --- one listing ---

    async def check(self, listing: Listing) -> Appraisal:
        self.progress.stage = "checking"
        await self.appraiser.add(listing)
        self.appraiser.arrivals_done()
        await self.appraiser.run()
        self.hunter.tools.db.commit()
        return self.appraised[-1]

    # --- what the appraiser reports ---

    def working_on(self, listing: Listing, fact: Fact) -> None:
        self.progress.current = {"title": listing.title or listing.address, "fact": fact.kind.value}
        self.publish()

    async def finished(self, dossier: Dossier, appraisal: Appraisal) -> None:
        listing = dossier.listing
        previous = self.hunter.appraisals.save(self.search.id, listing, appraisal)
        if appraisal.verdict == "match" and previous != "match" and appraisal.complete:
            self.outcome.new_matches.append(listing.key)
        self.verdicts[listing.key] = appraisal.verdict
        self.appraised.append(appraisal)
        if appraisal.verdict != "reject" or self.alone:
            self.hunter.events.publish(
                "hunt.listing", {"search_id": self.search.id, "card": card(listing, appraisal, dossier.place)}
            )
        self.publish()

    def publish(self) -> None:
        progress, counts = self.progress, self.appraiser.counts
        progress.facts = dict(self.investigator.found)
        progress.checked = dict(counts)
        progress.budget = {"pages": self.allowance.pages, "readings": self.allowance.readings}
        progress.assistant_problem = self.allowance.assistant_down
        progress.copies = self.outcome.copies
        progress.matches = sum(verdict == "match" for verdict in self.verdicts.values())
        progress.maybes = sum(verdict == "maybe" for verdict in self.verdicts.values())

        done = counts["finished"] + counts["rejected"]
        waiting = counts["seen"] - done
        elapsed = time.monotonic() - self.started
        progress.eta_seconds = round(elapsed / done * waiting) if done and progress.stage == "checking" else None
        self.report(progress.model_dump())


# --- Reading the portals ---


class Scan:
    """Every portal read in every area at once, page by page, keeping the progress up to date."""

    def __init__(
        self, portals: list[Portal], areas: list[str], filters: ScanFilters, progress: Progress, publish: Callable
    ):
        self.portals, self.areas, self.filters = portals, areas, filters
        self.progress, self.publish = progress, publish
        progress.portals = {p.name: PortalProgress(label=p.label, areas_total=len(areas)) for p in portals}

    def listings(self):
        """The listings as portals deliver them: an async stream, merged across portals and areas."""
        return stream.merge(*(self._area(portal, outcode) for portal in self.portals for outcode in self.areas))

    async def _area(self, portal: Portal, outcode: str) -> AsyncIterator[Listing]:
        state = self.progress.portals[portal.name]
        reached_end = False
        try:
            async for page in portal.scan(self.filters, outcode):
                for found in page.listings:
                    yield found
                state.found += len(page.listings)
                reached_end = page.last
                self.publish()
        except (Blocked, Broken, Gone) as error:
            state.failed += 1
            state.message = str(error)
            state.blocked = state.blocked or isinstance(error, Blocked)
        state.complete = state.complete and reached_end
        state.areas_done += 1
        if state.areas_done == state.areas_total:
            if state.failed < state.areas_total:
                state.status = "done"
            else:
                state.status = "blocked" if state.blocked else "problem"
        self.publish()


# --- Planning the areas ---


def reach_km(destination: Destination) -> float:
    """How far from a destination a home could be and still pass its limit."""
    stretch = 1 + destination.tolerance_pct / 100
    if destination.max_km:
        return destination.max_km * stretch
    speed, overhead = ESTIMATE[destination.mode]
    return max(1.0, ((destination.max_minutes or 0) * stretch - overhead) / 60 * speed / STREET_DETOUR * 1.3)


async def plan_areas(geo: Geo, wishlist: Wishlist) -> list[str]:
    """Postcode districts to read, closest to what matters first, taking turns between places."""
    groups: list[list[str]] = []
    wanted = [zone for zone in wishlist.zones if zone.geometry and not zone.avoid]
    if wanted:
        groups = [await geo.outcodes_in(zone.geometry) for zone in wanted if zone.geometry]
    else:
        for destination in wishlist.destinations:
            if destination.reach:  # the real area reachable in time
                groups.append(await geo.outcodes_in(destination.reach))
            elif destination.point:
                limited = destination.max_km or destination.max_minutes
                radius = reach_km(destination) if limited else DEFAULT_NEAR_KM
                groups.append(await geo.outcodes_near(destination.point, radius))
    areas: list[str] = []
    for rank in range(max((len(group) for group in groups), default=0)):
        areas += [group[rank] for group in groups if rank < len(group) and group[rank] not in areas]
    return areas[:MAX_AREAS]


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
        if not self.searches.get(search_id).ready:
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
        outcome = await self.hunter.hunt(self.searches.get(job.payload["search_id"]), report)
        return outcome.model_dump()

    async def _run_check(self, job: Job, report: Report) -> dict:
        listing = self.listings.get(job.payload["key"])
        if listing is None:
            raise NotFound("That listing is not stored any more")
        appraisal = await self.hunter.check(self.searches.get(job.payload["search_id"]), listing, report)
        return {"verdict": appraisal.verdict, "score": appraisal.score}
