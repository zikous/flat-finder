"""The operations behind both the web app (app.py) and the agent tools (mcp.py).

Both interfaces call the same methods here, so they always agree on what a search, a run or a result is.
"""
from __future__ import annotations

from . import extraction
from .llm import LLM
from .models import Criteria, Issue, Listing
from .search import RunInProgress, SearchRunner
from .store import Store
from .watch import Watcher

VERDICT_ORDER = {"match": 0, "maybe": 1, "reject": 2}


class NotFound(Exception):
    pass


class Service:
    def __init__(self, store: Store, runner: SearchRunner, watcher: Watcher, llm: LLM):
        self.llm = llm
        self.store = store
        self.runner = runner
        self.watcher = watcher

    # ------------------------------------------------------------------
    # Searches and criteria
    # ------------------------------------------------------------------

    def _search(self, search_id: int) -> dict:
        search = self.store.get_search(search_id)
        if not search:
            raise NotFound(f"Search {search_id} does not exist")
        return search

    def list_searches(self) -> list[dict]:
        return [self._overview(search) for search in self.store.list_searches()]

    def get_search(self, search_id: int) -> dict:
        return self._overview(self._search(search_id))

    def _overview(self, search: dict) -> dict:
        search_id = search["id"]
        counts = {"match": 0, "maybe": 0, "reject": 0}
        for sighting in self.store.sightings_for(search_id):
            if sighting["removed_at"] or sighting["verdict"] is None or sighting["fb_state"] == "dismissed":
                continue
            counts[sighting["verdict"]] += 1
        return {
            "id": search_id,
            "name": search["name"],
            "brief": search["brief"],
            "draft": search["draft"],
            "criteria": search["criteria"],
            "version": search["version"],
            "threshold": search["threshold"],
            "counts": counts,
            "watch": self.store.get_watch(search_id),
            "latest_run": self.store.latest_run(search_id),
            "active_run_id": self.runner.active_run_id(search_id),
            "notifications": self.store.notifications(search_id, limit=5),
            "updated_at": search["updated_at"],
        }

    def create_search(self) -> dict:
        search_id = self.store.create_search("New search", "", Criteria().model_dump())
        return self.get_search(search_id)

    def delete_search(self, search_id: int) -> None:
        self._search(search_id)
        self.runner.cancel(search_id)
        self.store.delete_search(search_id)

    async def read_brief(self, search_id: int, brief: str, followup: str | None = None) -> dict:
        """Read a brief (or a follow-up reply) with Claude and save the resulting draft.

        The brief is saved before Claude is called, so it survives if Claude is unavailable.
        """
        search = self._search(search_id)
        brief = brief.strip()
        self.store.save_draft(search_id, brief, search["draft"])

        previous = Criteria.model_validate(search["draft"]) if followup else None
        understanding = await extraction.understand_brief(self.llm, brief, previous, followup)
        return self._accept_draft(search_id, brief, understanding.criteria, understanding.issues, understanding.summary)

    def set_criteria(self, search_id: int, criteria: Criteria, brief: str | None = None) -> dict:
        """Submit structured criteria directly (used by agents and by the edit form)."""
        search = self._search(search_id)
        return self._accept_draft(search_id, brief if brief is not None else search["brief"], criteria, [], "")

    def _accept_draft(self, search_id: int, brief: str, criteria: Criteria, claude_issues: list[Issue],
                      summary: str) -> dict:
        draft = criteria.model_dump()
        issues = find_issues(criteria, claude_issues)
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

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------

    def start_run(self, search_id: int) -> dict:
        self._search(search_id)
        try:
            run_id = self.runner.start(search_id, trigger="manual")
        except RunInProgress as error:
            return {"run_id": error.run_id, "already_running": True}
        return {"run_id": run_id, "already_running": False}

    def get_run(self, run_id: int) -> dict:
        run = self.store.get_run(run_id)
        if not run:
            raise NotFound(f"Run {run_id} does not exist")
        return run

    def cancel_run(self, search_id: int) -> dict:
        self._search(search_id)
        return {"cancelled": self.runner.cancel(search_id)}

    def clear_results(self, search_id: int) -> None:
        self._search(search_id)
        if self.runner.active_run_id(search_id):
            raise ValueError("Stop the running search before clearing its results")
        self.store.clear_results(search_id)

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------

    def results(self, search_id: int, verdict: str | None = None, limit: int | None = None) -> list[dict]:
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

    def shortlist(self) -> list[dict]:
        """Every listing the renter saved, across all searches, newest first."""
        saved = []
        for search in self.store.list_searches():
            for card in self.results(search["id"]):
                if card["state"] == "saved":
                    saved.append({**card, "search_id": search["id"], "search_name": search["name"]})
        saved.sort(key=lambda card: card["first_seen"], reverse=True)
        return saved

    def _result_card(self, sighting: dict) -> dict:
        data = sighting["data"]
        detail = sighting["detail"] or {}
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
            "photo": data["photos"][0] if data["photos"] else None,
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

    def listing_detail(self, search_id: int, key: str) -> dict:
        sighting = self.store.get_sighting(search_id, key)
        if not sighting:
            raise NotFound("That listing is not in this search")
        card = next((item for item in self.results(search_id) if item["key"] == key), None)
        listing = Listing.model_validate({k: v for k, v in self.store.get_listing(key).items() if not k.startswith("_")})
        feedback = self.store.one(
            "SELECT state, note FROM feedback WHERE search_id=? AND listing_key=?", (search_id, key)
        )
        full = self.store.sightings_for(search_id)
        detail = next((s["detail"] for s in full if s["listing_key"] == key), None) or {}
        return {
            "card": card,
            "listing": listing.model_dump(),
            "verdict": detail,
            "price_history": self.store.price_history(key),
            "feedback": dict(feedback) if feedback else {"state": "none", "note": ""},
        }

    def set_feedback(self, search_id: int, key: str, state: str | None = None, note: str | None = None) -> dict:
        if state not in (None, "none", "saved", "dismissed"):
            raise ValueError("state must be saved, dismissed or none")
        if not self.store.get_sighting(search_id, key):
            raise NotFound("That listing is not in this search")
        return self.store.set_feedback(search_id, key, state, note)

    # ------------------------------------------------------------------
    # Watches
    # ------------------------------------------------------------------

    def start_watch(self, search_id: int, interval_minutes: int = 60, active_start: str | None = None,
                    active_end: str | None = None) -> dict:
        search = self._search(search_id)
        if search["criteria"] is None:
            raise ValueError("This search has no valid criteria yet")
        if interval_minutes < 5:
            raise ValueError("Check at most every 5 minutes, to be polite to the portals")
        return self.watcher.set_watch(search_id, interval_minutes, active_start, active_end)

    def stop_watch(self, search_id: int) -> None:
        self._search(search_id)
        self.watcher.remove_watch(search_id)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def find_issues(criteria: Criteria, claude_issues: list[Issue]) -> list[Issue]:
    """Python decides what blocks a search. Blocking questions come first, one at a time in the UI."""
    blocking: list[Issue] = []

    if not criteria.max_rent:
        blocking.append(Issue(field="max_rent", question="What is the most you can pay per month?", blocking=True))
    if not criteria.has_location_scope():
        blocking.append(Issue(
            field="location", question="Which area of London should I search, or is anywhere in London fine?",
            blocking=True,
        ))
    if criteria.min_rent and criteria.max_rent and criteria.min_rent > criteria.max_rent:
        blocking.append(Issue(
            field="min_rent", kind="contradiction", blocking=True,
            question=f"Your minimum rent (£{criteria.min_rent:,}) is above your maximum (£{criteria.max_rent:,}). Which is right?",
        ))
    if (criteria.min_bedrooms is not None and criteria.max_bedrooms is not None
            and criteria.min_bedrooms > criteria.max_bedrooms):
        blocking.append(Issue(
            field="min_bedrooms", kind="contradiction", blocking=True,
            question="Your minimum number of bedrooms is above your maximum. Which is right?",
        ))

    # Claude's own issues are shown too, but only the ones Python agrees are blocking can stop a search.
    # (Missing rent/location are already covered above, so skip Claude's duplicates.)
    covered = {issue.field for issue in blocking}
    others = []
    for issue in claude_issues:
        if issue.field in covered:
            continue
        others.append(issue.model_copy(update={"blocking": issue.blocking and issue.kind == "contradiction"}))

    return blocking + others


def search_name(criteria: Criteria) -> str:
    place = "All London" if criteria.all_london else (criteria.location or "London")
    return f"{place} · up to £{criteria.max_rent:,}" if criteria.max_rent else place
