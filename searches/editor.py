"""Create and edit saved rental searches."""

from __future__ import annotations

from dataclasses import dataclass

from hunt.queue import Jobs
from hunt.watches import Alerts, Watcher
from places.geo import Geo
from places.travel import Travel, circle
from ranking.appraisals import Appraisals
from searches.brief import Interview, apply_answer, describe_changes, keep_known_places, open_questions
from searches.saved import NotFound, Search, Searches
from searches.wishlist import DEFAULT_NEAR_KM, Wishlist


@dataclass
class SearchEditor:
    searches: Searches
    locations: WishlistLocations
    interview: Interview
    overview: SearchOverview
    alerts: Alerts
    watcher: Watcher

    def list_searches(self) -> list[dict]:
        """Every saved search with its counts, watch, unseen alerts and latest hunt."""
        unseen = self.alerts.unseen()
        return [self.overview.present(search, unseen) for search in self.searches.all()]

    def get_search(self, search_id: int) -> dict:
        """One search: its brief, wishlist, open questions, counts, watch and latest hunt."""
        return self.overview.present(self.searches.get(search_id), self.alerts.unseen())

    def create_search(self, name: str = "New search") -> dict:
        """Start an empty search. Fill it with read_brief or edit_wishlist."""
        return self.overview.present(self.searches.create(name), {})

    def update_settings(self, search_id: int, name: str | None, threshold: int | None) -> dict:
        search = self.searches.get(search_id)
        if name is not None:
            search.name = name.strip() or search.name
        if threshold is not None:
            search.threshold = max(50, min(95, threshold))
        if name is not None or threshold is not None:
            search = self.searches.save(search)
        return self.overview.present(search, self.alerts.unseen())

    def delete_search(self, search_id: int) -> None:
        self.watcher.unwatch(search_id)
        self.searches.delete(search_id)

    async def read_brief(self, search_id: int, brief: str) -> dict:
        """Read the renter's own words into a wishlist, with every open question at once."""
        search = self.searches.get(search_id)
        before = search.draft
        reading = await self.interview.read(brief)
        search.brief, search.summary = brief, reading.summary
        search.draft = await self.locations.resolve(keep_known_places(reading.wishlist, before))
        search.questions = open_questions(search.draft, reading.questions)
        if search.name == "New search":
            has_place = search.draft.destinations or search.draft.zones
            search.name = self._name_for(search.draft) if has_place else brief.strip()[:48]
        return {
            **self.overview.present(self.searches.save(search), {}),
            "changes": describe_changes(before, search.draft),
        }

    async def answer_questions(self, search_id: int, answers: dict[str, str], note: str = "") -> dict:
        """Apply answers to open questions (by field). Answers that are not a plain value, and `note`, go to the
        assistant as a follow-up."""
        search = self.searches.get(search_id)
        before = search.draft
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
        search.draft = await self.locations.resolve(draft)
        search.questions = open_questions(search.draft, suggested)
        return {
            **self.overview.present(self.searches.save(search), {}),
            "changes": describe_changes(before, search.draft),
        }

    async def edit_wishlist(self, search_id: int, wishlist: Wishlist) -> dict:
        """Replace the wishlist with the renter's own edits (from the form or the map)."""
        search = self.searches.get(search_id)
        search.draft = await self.locations.resolve(wishlist.tidy())
        search.questions = open_questions(search.draft, [q for q in search.questions if not q.blocking])
        if search.name == "New search" and (search.draft.destinations or search.draft.zones):
            search.name = self._name_for(search.draft)
        return self.overview.present(self.searches.save(search), {})

    @staticmethod
    def _name_for(wishlist: Wishlist) -> str:
        place = wishlist.destinations[0].label if wishlist.destinations else wishlist.zones[0].label
        budget = f" · up to £{wishlist.budget.max:,}" if wishlist.budget.max else ""
        return f"{place}{budget}"


# --- Presenting a search ---


@dataclass
class SearchOverview:
    jobs: Jobs
    watcher: Watcher
    appraisals: Appraisals

    def present(self, search: Search, unseen: dict[int, int]) -> dict:
        latest = self.jobs.latest(f"hunt:{search.id}")
        return {
            **search.model_dump(),
            # What is still missing, worked out fresh: the form marks these fields.
            "questions": [q.model_dump() for q in open_questions(search.draft, search.questions)],
            "ready": search.ready,
            "counts": self.appraisals.counts(search.id),
            "watch": self.watcher.get(search.id),
            "unseen_alerts": unseen.get(search.id, 0),
            "hunt": latest.model_dump() if latest else None,
        }


# --- Finding the places on the map ---


@dataclass
class WishlistLocations:
    geo: Geo
    travel: Travel

    async def resolve(self, wishlist: Wishlist) -> Wishlist:
        """Look up every destination and named area that is not on the map yet."""
        for destination in wishlist.destinations:
            if destination.point is None:
                found = await self.geo.locate(destination.query)
                destination.point = found.point if found else None
            if not (destination.max_km or destination.max_minutes):
                destination.max_km = DEFAULT_NEAR_KM  # "near X" always means some distance, so the map can show it
            # The real area reachable in time (worked out again only when the place or its limit changes).
            key = destination.reach_key()
            if key is None or destination.point is None:
                destination.reach = destination.reach_basis = None
            elif key != destination.reach_basis:
                stretch = 1 + destination.tolerance_pct / 100
                if destination.max_minutes:
                    minutes = destination.max_minutes * stretch
                    destination.reach = await self.travel.reach(destination.point, minutes, destination.mode)
                else:
                    destination.reach = circle(destination.point, (destination.max_km or 0) * stretch)
                destination.reach_basis = key if destination.reach else None
        for zone in wishlist.zones:
            if zone.geometry is None and zone.radius_km and zone.point:
                zone.geometry = circle(zone.point, zone.radius_km)
            elif zone.geometry is None:
                zone.geometry = await self.geo.area(zone.label)
                found = await self.geo.locate(zone.label)
                zone.point = zone.point or (found.point if found else None)
        return wishlist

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
