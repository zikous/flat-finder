"""Finder: everything the app can do, one method per use case. The HTTP routes only call these."""

from __future__ import annotations

from pathlib import Path

from core.appraisal.appraisals import Appraisals, Sort
from core.appraisal.reading import Reader
from core.appraisal.verdict import Appraisal
from core.countries import Country, countries, selected_country
from core.hunting.hunt import Hunter, card
from core.hunting.jobs import Job, Jobs
from core.hunting.watch import Alerts, Watcher
from core.market.gallery import Gallery
from core.market.listing import Listing, Listings
from core.places.travel import circle
from core.wishlist.interview import Interview, apply_answer, describe_changes, keep_known_places, open_questions
from core.wishlist.search import Incompatible, NotFound, Search, Searches
from core.wishlist.wishlist import Wishlist
from infra.assistant import Assistant
from infra.db import Database
from infra.events import EventBus
from infra.http import Blocked, Broken, Gone, SmartClient
from infra.limits import Limits


class Finder:
    def __init__(self, data: Path, country: Country | None = None):
        """`data` is the folder for the database, cached pages and prepared photos; `country` is where the homes are."""
        self.country = country or selected_country()
        self.db = Database(data / "finder.db")
        self.events = EventBus()
        self.limits = Limits()
        self.http = SmartClient(data / "http-cache", self.limits)
        self.geo = self.country.geo(self.http, self.db)
        self.travel = self.country.travel(self.http)
        self.assistant = Assistant(self.db, self.limits, self.events)
        self.gallery = Gallery(self.http, data / "photos")
        self.listings = Listings(self.db)
        self.searches = Searches(self.db)
        self.appraisals = Appraisals(self.db)
        self.interview = Interview(self.assistant, self.country)
        self.portals = self.country.portals(self.http)
        self.hunter = Hunter(
            self.db,
            self.events,
            self.listings,
            self.appraisals,
            self.portals,
            self.geo,
            self.travel,
            Reader(self.assistant, self.gallery),
        )
        self.jobs = Jobs(self.db, self.events, self.country.code)
        self.jobs.handle("hunt", self._run_hunt)
        self.jobs.handle("check_listing", self._run_check)
        self.alerts = Alerts(self.db, self.events)
        self.watcher = Watcher(self.db, self.jobs, self.alerts, self._title)

    async def start(self) -> None:
        self.db.start()
        self.jobs.start()
        self.watcher.start(self.country.code)

    async def stop(self) -> None:
        self.watcher.stop()
        await self.jobs.stop()
        await self.assistant.close()
        await self.http.close()
        await self.db.close()

    # --- searches ------------------------------------------------------------------------------------------------

    def list_searches(self) -> list[dict]:
        """Every saved search with its counts, watch, unseen alerts and latest hunt."""
        unseen = self.alerts.unseen()
        return [self._overview(search, unseen) for search in self.searches.all()]

    def get_search(self, search_id: int) -> dict:
        """One search: its brief, wishlist, open questions, counts, watch and latest hunt."""
        return self._overview(self.searches.get(search_id), self.alerts.unseen())

    def create_search(self, name: str = "New search") -> dict:
        """Start an empty search. Fill it with read_brief or edit_wishlist."""
        return self._overview(self.searches.create(name, country=self.country.code), {})

    def rename_search(self, search_id: int, name: str) -> dict:
        search = self.searches.get(search_id)
        search.name = name.strip() or search.name
        return self._overview(self.searches.save(search), {})

    def delete_search(self, search_id: int) -> None:
        self.watcher.unwatch(search_id)
        self.searches.delete(search_id)

    def set_threshold(self, search_id: int, threshold: int) -> dict:
        search = self.searches.get(search_id)
        search.threshold = max(50, min(95, threshold))
        return self._overview(self.searches.save(search), {})

    def _overview(self, search: Search, unseen: dict[int, int]) -> dict:
        latest = self.jobs.latest(f"hunt:{search.id}")
        return {
            **search.model_dump(),
            # What is still missing, worked out fresh: the form marks these fields.
            "questions": [q.model_dump() for q in open_questions(search.draft, search.questions)],
            "ready": search.ready,
            "compatible": search.country == self.country.code,
            "country_name": self._country_name(search.country),
            "counts": self.appraisals.counts(search.id),
            "watch": self.watcher.get(search.id),
            "unseen_alerts": unseen.get(search.id, 0),
            "hunt": latest.model_dump() if latest else None,
        }

    def _country_name(self, code: str) -> str:
        known = countries().get(code)
        return known.name if known else code.upper()

    def _usable(self, search: Search) -> Search:
        """Searches made for another country can be looked at and deleted, but not changed or hunted with."""
        if search.country != self.country.code:
            raise Incompatible(
                f"“{search.name}” was made for {self._country_name(search.country)}, "
                f"but this setup searches {self.country.name}."
            )
        return search

    def country_info(self) -> dict:
        """The country this setup searches in, and the other countries the app knows about."""
        return {
            "active": self.country.info(self.portals),
            "countries": [
                {"code": c.code, "name": c.name, "active": c.code == self.country.code} for c in countries().values()
            ],
        }

    # --- describing what the renter wants ------------------------------------------------------------------------

    async def read_brief(self, search_id: int, brief: str) -> dict:
        """Read the renter's own words into a wishlist, with every open question at once."""
        search = self._usable(self.searches.get(search_id))
        before = search.draft
        reading = await self.interview.read(brief)
        search.brief, search.summary = brief, reading.summary
        search.draft = await self._placed(keep_known_places(reading.wishlist, before))
        search.questions = open_questions(search.draft, reading.questions)
        if search.name == "New search":
            has_place = search.draft.destinations or search.draft.zones
            search.name = self._name_for(search.draft) if has_place else brief.strip()[:48]
        return {**self._overview(self.searches.save(search), {}), "changes": describe_changes(before, search.draft)}

    async def answer_questions(self, search_id: int, answers: dict[str, str], note: str = "") -> dict:
        """Apply answers to open questions (by field). Answers that are not a plain value, and `note`, go to the
        assistant as a follow-up."""
        search = self._usable(self.searches.get(search_id))
        before = search.draft.model_copy(deep=True)
        draft = search.draft.model_copy(deep=True)
        leftovers = []
        for field, answer in answers.items():
            if not apply_answer(draft, field, answer):
                question = next((q.text for q in search.questions if q.field == field), field)
                leftovers.append(f"{question} {answer}")
        suggested = [q for q in search.questions if q.field not in answers]
        if leftovers or note.strip():
            follow_up = "\n".join([*leftovers, note.strip()]).strip()
            reading = await self.interview.read(search.brief, current=draft, follow_up=follow_up)
            draft, suggested = reading.wishlist, reading.questions
            search.summary = reading.summary or search.summary
        search.draft = await self._placed(draft)
        search.questions = open_questions(search.draft, suggested)
        return {**self._overview(self.searches.save(search), {}), "changes": describe_changes(before, search.draft)}

    async def edit_wishlist(self, search_id: int, wishlist: Wishlist) -> dict:
        """Replace the wishlist with the renter's own edits (from the form or the map)."""
        search = self._usable(self.searches.get(search_id))
        search.draft = await self._placed(wishlist.tidy())
        search.questions = open_questions(search.draft, [q for q in search.questions if not q.blocking])
        if search.name == "New search" and (search.draft.destinations or search.draft.zones):
            search.name = self._name_for(search.draft)
        return self._overview(self.searches.save(search), {})

    async def _placed(self, wishlist: Wishlist) -> Wishlist:
        """Look up every destination and named area that is not on the map yet."""
        for destination in wishlist.destinations:
            if destination.point is None:
                found = await self.geo.locate(destination.query)
                destination.point = found.point if found else None
            # The real area reachable in time (worked out again only when the place or its limit changes).
            key = destination.reach_key()
            if key is None:
                destination.reach = destination.reach_basis = None
            elif key != destination.reach_basis:
                stretch = 1 + destination.tolerance_pct / 100
                if destination.max_minutes:
                    minutes = destination.max_minutes * stretch
                    destination.reach = await self.travel.reach(destination.point, minutes, destination.mode)
                else:
                    destination.reach = circle(destination.point, destination.max_km * stretch)
                destination.reach_basis = key if destination.reach else None
        for zone in wishlist.zones:
            if zone.geometry is None and zone.radius_km and zone.point:
                zone.geometry = circle(zone.point, zone.radius_km)
            elif zone.geometry is None:
                zone.geometry = await self.geo.area(zone.label)
                found = await self.geo.locate(zone.label)
                zone.point = zone.point or (found.point if found else None)
        return wishlist

    def _name_for(self, wishlist: Wishlist) -> str:
        place = wishlist.destinations[0].label if wishlist.destinations else wishlist.zones[0].label
        budget = f" · up to {self.country.money(wishlist.budget.max)}" if wishlist.budget.max else ""
        return f"{place}{budget}"

    async def find_area(self, query: str) -> dict:
        """The real shape of a named area (a neighbourhood, a borough, a town), to search in or to avoid."""
        geometry = await self.geo.area(query)
        if geometry is None:
            raise NotFound(f"Couldn't find the area “{query}”")
        found = await self.geo.locate(query)
        point = found.point.model_dump() if found else None
        return {"label": query.split(",")[0].strip(), "geometry": geometry, "point": point}

    async def suggest_place(self, query: str) -> list[dict]:
        """Places matching what the renter is typing, for the place picker."""
        return [suggestion.model_dump() for suggestion in await self.geo.suggest(query)]

    # --- hunting -------------------------------------------------------------------------------------------------

    def start_hunt(self, search_id: int) -> dict:
        """Search the portals and appraise what they offer. Returns the job; follow it with wait_for_job."""
        search = self._usable(self.searches.get(search_id))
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
        self._usable(self.searches.get(search_id))
        return self.jobs.enqueue(
            "check_listing", {"search_id": search_id, "key": key}, dedupe_key=f"check:{search_id}:{key}"
        ).model_dump()

    async def _run_hunt(self, job: Job, report) -> dict:
        search = self._usable(self.searches.get(job.payload["search_id"]))
        outcome = await self.hunter.hunt(search, report)
        return outcome.model_dump()

    async def _run_check(self, job: Job, report) -> dict:
        search = self._usable(self.searches.get(job.payload["search_id"]))
        listing = self.listings.get(job.payload["key"])
        if listing is None:
            raise NotFound("That listing is not stored any more")
        appraisal = await self.hunter.check(search, listing, report)
        return {"verdict": appraisal.verdict, "score": appraisal.score}

    # --- results -------------------------------------------------------------------------------------------------

    def results(
        self,
        search_id: int,
        verdicts: list[str] | None = None,
        sort: Sort = "score",
        saved_only: bool = False,
        include_dismissed: bool = False,
        include_removed: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        """Appraised listings of a search, best first, with how many there are of each verdict."""
        self.searches.get(search_id)
        rows = self.appraisals.results(
            search_id,
            verdicts or ["match", "maybe"],
            sort,
            saved_only,
            include_dismissed,
            include_removed,
            limit,
            offset,
        )
        return {"counts": self.appraisals.counts(search_id), "items": [self._card(row) for row in rows]}

    def _card(self, row: dict) -> dict:
        listing = Listing.model_validate(row["listing"])
        result = card(listing, Appraisal.model_validate(row["appraisal"]))
        history = self.listings.price_history(listing.key)
        drop = history[-2]["rent"] - history[-1]["rent"] if len(history) >= 2 else 0
        return {
            **result,
            "state": row["state"],
            "note": row["note"],
            "removed": row["removed_at"] is not None,
            "first_seen": row["first_seen"],
            "price_drop": drop if drop > 0 else 0,
        }

    async def listing(self, search_id: int, key: str) -> dict:
        """Everything about one listing for this search: full photos, the criterion-by-criterion appraisal,
        what the assistant saw in the photos, price history and the renter's note."""
        row = self.appraisals.one(search_id, key)
        if row is None:
            raise NotFound("That listing is not in this search")
        listing = Listing.model_validate(row["listing"])
        if not listing.detailed:
            portal = next((p for p in self.portals if p.name == listing.portal), None)
            try:
                opened = await portal.open(listing.model_copy(deep=True)) if portal else listing
                listing, _ = self.listings.save(opened)
            except (Blocked, Broken, Gone):
                pass
        return {
            "listing": listing.model_dump(),
            "appraisal": row["appraisal"],
            "card": self._card({**row, "listing": listing.model_dump()}),
            "price_history": self.listings.price_history(key),
            "feedback": {"state": row["state"], "note": row["note"]},
        }

    def give_feedback(self, search_id: int, key: str, state: str | None = None, note: str | None = None) -> dict:
        """Save or dismiss a listing (state: saved, dismissed or none) and/or attach a note. Notes and choices
        teach the assistant this renter's taste for the next readings."""
        if state not in (None, "none", "saved", "dismissed"):
            raise ValueError("state must be saved, dismissed or none")
        return self.appraisals.set_feedback(search_id, key, state, note)

    def shortlist(self) -> list[dict]:
        """Every saved listing across all searches."""
        return [
            {**self._card(row), "search_id": row["search_id"], "search_name": row["search_name"]}
            for row in self.appraisals.shortlist(self.country.code)
        ]

    # --- watching ------------------------------------------------------------------------------------------------

    def watch(
        self, search_id: int, interval_minutes: int = 60, active_start: str | None = None, active_end: str | None = None
    ) -> dict:
        """Hunt this search again every `interval_minutes` (optionally only between two HH:MM times), with alerts
        for new matches and price drops."""
        if not self._usable(self.searches.get(search_id)).ready:
            raise ValueError("Answer the open questions first: this search can't be watched yet")
        return self.watcher.watch(search_id, interval_minutes, active_start, active_end)

    def unwatch(self, search_id: int) -> None:
        self.watcher.unwatch(search_id)

    def list_alerts(self, search_id: int | None = None) -> dict:
        """Recent alerts (new matches, price drops), and how many are unseen per search."""
        return {"items": self.alerts.recent(search_id), "unseen": self.alerts.unseen()}

    def mark_alerts_seen(self, search_id: int | None = None) -> None:
        self.alerts.mark_seen(search_id)

    def _title(self, key: str) -> str:
        listing = self.listings.get(key)
        return (listing.title or listing.address) if listing else key

    # --- the assistant -------------------------------------------------------------------------------------------

    def assistant_status(self) -> dict:
        """Which assistant is selected, whether it is installed, and whether it is working right now."""
        return self.assistant.status()

    def select_assistant(self, name: str) -> dict:
        return self.assistant.select(name)
