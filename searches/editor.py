"""Create and edit saved rental searches."""

from __future__ import annotations

from dataclasses import dataclass

from hunt.alerts import Alerts
from hunt.watches import Watcher
from places.cities import city as city_named
from places.wishlist import WishlistLocations
from searches.answers import apply_answer, describe_changes, keep_known_places, open_questions
from searches.brief import Interview
from searches.overview import SearchOverview
from searches.saved import Searches
from searches.wishlist import Wishlist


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
        budget = f" · up to {city_named(wishlist.city).money(wishlist.budget.max)}" if wishlist.budget.max else ""
        return f"{place}{budget}"
