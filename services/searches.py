"""What the app can do with searches. Shared by the web routes and the agent tools."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from models import Criteria, Issue, Listing
from providers.llm import LLM
from services.extraction import understand_brief
from services.runner import RunInProgress, SearchRunner
from services.watcher import Watcher
from store import Store

VERDICT_ORDER = {"match": 0, "maybe": 1, "reject": 2}


class NotFound(Exception):
    pass


class SearchService:
    def __init__(self, store: Store, runner: SearchRunner, llm: LLM, watcher: Watcher):
        self.llm = llm
        self.store = store
        self.runner = runner
        self.watcher = watcher

    def _search(self, search_id: int) -> dict:
        search = self.store.get_search(search_id)
        if not search:
            raise NotFound(f"Search {search_id} does not exist")
        return search

    def list_searches(self) -> list[dict]:
        """List saved searches with their match counts, latest run and watch status."""
        return [self._overview(search) for search in self.store.list_searches()]

    def get_search(self, search_id: int) -> dict:
        return self._overview(self._search(search_id))

    def _overview(self, search: dict) -> dict:
        search_id = search["id"]
        return {
            **{
                key: search[key]
                for key in ("id", "name", "brief", "draft", "criteria", "version", "threshold", "updated_at")
            },
            "counts": self.store.verdict_counts(search_id),
            "watch": self.store.get_watch(search_id),
            "latest_run": self.store.latest_run(search_id),
            "active_run_id": self.runner.active_run_id(search_id),
            "notifications": self.store.notifications(search_id, limit=5),
        }

    def assistant_status(self) -> dict:
        """Which AI assistant is selected, and whether it is working right now."""
        return self.llm.status()

    def select_assistant(self, provider: str) -> dict:
        if self.runner.is_busy():
            raise ValueError("A search is running. Switch the assistant once it has finished.")
        self.llm.select(provider)
        return self.llm.status()

    def listen(self, search_id: int, receiver):
        """Call `receiver(sender, event)` for every progress update of this search while the `with` block is open."""
        self._search(search_id)
        return self.runner.events.connected_to(receiver, sender=search_id)

    def create_search(self, criteria: Criteria | None = None, brief: str = "") -> dict:
        """Create a search. With structured criteria (max_rent and a location or all_london are required) it
        returns the search, whether it is ready to run, and any questions to put to the renter. Without
        criteria it creates an empty search for the renter to fill in."""
        search_id = self.store.create_search("New search", "", Criteria().model_dump())
        if criteria is None:
            return self.get_search(search_id)
        return self.set_criteria(search_id, criteria, brief)

    def delete_search(self, search_id: int) -> None:
        self._search(search_id)
        self.runner.cancel(search_id)
        self.watcher.unschedule(search_id)
        self.store.delete_search(search_id)

    async def read_brief(self, search_id: int, brief: str, followup: str | None = None) -> dict:
        """Read a brief (or a follow-up reply) with the assistant and save the resulting draft.

        The brief is saved before the assistant is called, so it survives an outage.
        """
        search = self._search(search_id)
        brief = brief.strip()
        self.store.save_draft(search_id, brief, search["draft"])

        previous = Criteria.model_validate(search["draft"]) if followup else None
        understanding = await understand_brief(self.llm, brief, previous, followup)
        return self._accept_draft(search_id, brief, understanding.criteria, understanding.issues, understanding.summary)

    async def reply(self, search_id: int, text: str) -> dict:
        """Answer a question, or correct the summary, in plain English."""
        search = self._search(search_id)
        return await self.read_brief(search_id, search["brief"], followup=text)

    def set_criteria(self, search_id: int, criteria: Criteria, brief: str | None = None) -> dict:
        """Replace a search's criteria. Changed criteria rescore the saved listings on the next run."""
        search = self._search(search_id)
        return self._accept_draft(search_id, brief if brief is not None else search["brief"], criteria, [], "")

    def _accept_draft(
        self, search_id: int, brief: str, criteria: Criteria, assistant_issues: list[Issue], summary: str
    ) -> dict:
        draft = criteria.model_dump()
        issues = find_issues(criteria, assistant_issues)
        blocking = next((issue for issue in issues if issue.blocking), None)

        # Keep a name the renter chose; only rename searches still carrying the automatic name.
        search = self._search(search_id)
        automatic_names = {"New search"}
        if search["criteria"]:
            automatic_names.add(search_name(Criteria.model_validate(search["criteria"])))
        name = search_name(criteria) if search["name"] in automatic_names else None

        self.store.save_draft(search_id, brief, draft, name=name)
        if blocking is None:
            self.store.commit_criteria(search_id, draft)
        # With a blocking issue the draft is kept, but the last valid criteria stay active.

        return {
            "search": self.get_search(search_id),
            "summary": summary,
            "issues": [issue.model_dump() for issue in issues],
            "blocking": blocking.model_dump() if blocking else None,
            "ready": blocking is None,
        }

    def rename(self, search_id: int, name: str) -> dict:
        search = self._search(search_id)
        name = name.strip()
        if not name:
            raise ValueError("A search needs a name")
        self.store.save_draft(search_id, search["brief"], search["draft"], name=name)
        return self.get_search(search_id)

    def set_threshold(self, search_id: int, threshold: int) -> dict:
        search = self._search(search_id)
        if search["criteria"] is None:
            raise ValueError("This search has no valid criteria yet")
        self.store.commit_criteria(search_id, search["criteria"], threshold=threshold)
        return self.get_search(search_id)

    async def start_run(self, search_id: int) -> dict:
        """Start a run and return its run_id straight away. If one is already running, its id is returned."""
        self._search(search_id)
        try:
            run_id = self.runner.start(search_id, trigger="manual")
        except RunInProgress as error:
            return {"run_id": error.run_id, "already_running": True}
        return {"run_id": run_id, "already_running": False}

    def get_run(self, run_id: int) -> dict:
        """Progress of a run: status (running, completed, partial, failed, cancelled, interrupted),
        per-portal scan state (including blocked or broken portals) and counts."""
        run = self.store.get_run(run_id)
        if not run:
            raise NotFound(f"Run {run_id} does not exist")
        return run

    async def cancel_run(self, search_id: int) -> dict:
        """Stop the running search, if any. Listings found so far are kept."""
        self._search(search_id)
        return {"cancelled": self.runner.cancel(search_id)}

    def clear_results(self, search_id: int) -> None:
        """Delete this search's results (listings stay cached for other searches)."""
        self._search(search_id)
        if self.runner.active_run_id(search_id):
            raise ValueError("Stop the running search before clearing its results")
        self.store.clear_results(search_id)

    def results(self, search_id: int, verdict: str | None = None, limit: int | None = None) -> list[dict]:
        """Ranked listings for a search, best first. verdict may be match, maybe or reject."""
        self._search(search_id)
        items = []
        for sighting in self.store.sightings_for(search_id):
            if sighting["verdict"] is None:
                continue
            if verdict and sighting["verdict"] != verdict:
                continue
            items.append(self._result_card(sighting))
        items.sort(key=lambda item: (item["removed"], VERDICT_ORDER[item["verdict"]], -item["score"]))
        return items[:limit] if limit else items

    def get_shortlist(self) -> list[dict]:
        """Every listing the renter has saved, across all searches."""
        saved = []
        for search in self.store.list_searches():
            for sighting in self.store.sightings_for(search["id"], saved_only=True):
                card = self._result_card(sighting)
                saved.append({**card, "search_id": search["id"], "search_name": search["name"]})
        saved.sort(key=lambda card: card["first_seen"], reverse=True)
        return saved

    def _result_card(self, sighting: dict, history: list[dict] | None = None) -> dict:
        data = sighting["data"]
        detail = sighting["detail"] or {}
        if history is None:
            history = self.store.price_history(sighting["listing_key"])
        price_drop = None
        if len(history) >= 2 and history[-1]["price"] < history[-2]["price"]:
            price_drop = {"from": history[-2]["price"], "to": history[-1]["price"]}
        return {
            "key": sighting["listing_key"],
            "portal": data["portal"],
            "url": data["url"],
            "title": data["title"],
            "address": data["address"],
            "area": data["area"],
            "price_pcm": data["price_pcm"],
            "bedrooms": data["bedrooms"],
            "photos": data["photos"],
            "added": data["added"],
            "first_seen": sighting["first_seen"],
            "verdict": sighting["verdict"],
            "score": sighting["score"],
            "headline": detail.get("headline", ""),
            "distance_km": detail.get("distance_km"),
            "state": sighting["fb_state"],
            "removed": sighting["removed_at"] is not None,
            "price_drop": price_drop,
        }

    async def listing_detail(self, search_id: int, key: str) -> dict:
        """Everything stored about one listing: score breakdown, evidence quotes, risks, price history."""
        sighting = self.store.get_sighting(search_id, key)
        if not sighting:
            raise NotFound("That listing is not in this search")
        listing = await self.runner.full_listing(Listing.model_validate(sighting["data"]))
        sighting["data"] = listing.model_dump()
        history = self.store.price_history(key)
        return {
            "card": self._result_card(sighting, history) if sighting["verdict"] is not None else None,
            "listing": sighting["data"],
            "verdict": sighting["detail"] or {},
            "price_history": history,
            "feedback": {"state": sighting["fb_state"], "note": sighting["fb_note"]},
        }

    def set_feedback(self, search_id: int, key: str, state: str | None = None, note: str | None = None) -> dict:
        """Save or dismiss a listing (state: saved, dismissed or none) and/or attach a note."""
        if state not in (None, "none", "saved", "dismissed"):
            raise ValueError("state must be saved, dismissed or none")
        if not self.store.get_sighting(search_id, key):
            raise NotFound("That listing is not in this search")
        return self.store.set_feedback(search_id, key, state, note)

    def start_watch(
        self, search_id: int, interval_minutes: int = 60, active_start: str | None = None, active_end: str | None = None
    ) -> dict:
        """Re-run the search on a schedule and flag new matches and price drops in the web app.
        The first scheduled run is a silent baseline. active_start/active_end are optional HH:MM local times."""
        search = self._search(search_id)
        if search["criteria"] is None:
            raise ValueError("This search has no valid criteria yet")
        if interval_minutes < 5:
            raise ValueError("Check at most every 5 minutes, to be polite to the portals")
        first_run = datetime.now(timezone.utc) + timedelta(minutes=interval_minutes)
        self.store.put_watch(
            search_id, interval_minutes, active_start, active_end, first_run.isoformat(timespec="seconds")
        )
        self.watcher.schedule(search_id, interval_minutes)
        return self.store.get_watch(search_id)

    def stop_watch(self, search_id: int) -> None:
        """Stop watching a search."""
        self._search(search_id)
        self.store.delete_watch(search_id)
        self.watcher.unschedule(search_id)


def find_issues(criteria: Criteria, assistant_issues: list[Issue]) -> list[Issue]:
    """Python decides what blocks a search. Blocking questions come first, one at a time in the UI."""
    blocking: list[Issue] = []

    if not criteria.max_rent:
        blocking.append(Issue(field="max_rent", question="What is the most you can pay per month?", blocking=True))
    if not criteria.has_location_scope():
        blocking.append(
            Issue(
                field="location",
                question="Which area of London should I search, or is anywhere in London fine?",
                blocking=True,
            )
        )
    if criteria.min_rent and criteria.max_rent and criteria.min_rent > criteria.max_rent:
        blocking.append(
            Issue(
                field="min_rent",
                kind="contradiction",
                blocking=True,
                question=(
                    f"Your minimum rent (£{criteria.min_rent:,}) is above your maximum "
                    f"(£{criteria.max_rent:,}). Which is right?"
                ),
            )
        )
    if (
        criteria.min_bedrooms is not None
        and criteria.max_bedrooms is not None
        and criteria.min_bedrooms > criteria.max_bedrooms
    ):
        blocking.append(
            Issue(
                field="min_bedrooms",
                kind="contradiction",
                blocking=True,
                question="Your minimum number of bedrooms is above your maximum. Which is right?",
            )
        )

    # Claude's own issues are shown too, but only the ones Python agrees are blocking can stop a search.
    # (Missing rent/location are already covered above, so skip Claude's duplicates.)
    covered = {issue.field for issue in blocking}
    others = []
    for issue in assistant_issues:
        if issue.field in covered:
            continue
        others.append(issue.model_copy(update={"blocking": issue.blocking and issue.kind == "contradiction"}))

    return blocking + others


def search_name(criteria: Criteria) -> str:
    place = "All London" if criteria.all_london else (criteria.location or "London")
    return f"{place} · up to £{criteria.max_rent:,}" if criteria.max_rent else place
