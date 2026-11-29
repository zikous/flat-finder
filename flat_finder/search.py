"""Coordinates one search run: scan portals, store listings, locate, analyse and score them."""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field

from . import config, extraction
from .events import EventHub
from .llm import LLM, LLMUnavailable
from .geo import Geocoder, distance_km
from .matching import Position, evaluate, evaluation_key, hard_rejections
from .models import Criteria, Listing, Qualitative
from .sources import Source, all_sources
from .sources.http import PoliteClient, SourceBlocked, SourceBroken
from .store import Store, now

MAX_GEOCODES_PER_RUN = 60
MIN_PRICE_DROP_GBP = 25


class RunInProgress(Exception):
    def __init__(self, run_id: int):
        super().__init__(f"A run is already in progress (run {run_id})")
        self.run_id = run_id


@dataclass
class RunOutcome:
    """What a finished run found. The watcher decides what is worth a notification."""

    search_id: int
    run_id: int
    status: str
    new_keys: list[str] = field(default_factory=list)
    price_drops: list[tuple[str, int, int]] = field(default_factory=list)  # (listing key, old, new)


class SearchRunner:
    def __init__(self, store: Store, hub: EventHub, llm: LLM):
        self.store = store
        self.llm = llm
        self.hub = hub
        self.http = PoliteClient()
        self.geocoder = Geocoder(store)
        self.sources: dict[str, Source] = {source.name: source for source in all_sources()}
        self._tasks: dict[int, asyncio.Task] = {}  # search id -> running task
        self._run_ids: dict[int, int] = {}  # search id -> run id
        self.on_finished = None  # set by the watcher: async callable(RunOutcome)

    async def close(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await self.http.close()
        await self.geocoder.close()

    # ------------------------------------------------------------------
    # Starting and stopping
    # ------------------------------------------------------------------

    def is_busy(self) -> bool:
        return bool(self._tasks)

    def active_run_id(self, search_id: int) -> int | None:
        return self._run_ids.get(search_id)

    def start(self, search_id: int, trigger: str = "manual") -> int:
        """Begin a run in the background and return its id straight away."""
        if search_id in self._tasks:
            raise RunInProgress(self._run_ids[search_id])

        search = self.store.get_search(search_id)
        if not search or not search["criteria"]:
            raise ValueError("This search has no valid criteria yet")

        run_id = self.store.create_run(search_id, trigger)
        self._run_ids[search_id] = run_id
        task = asyncio.create_task(self._execute(search, run_id))
        self._tasks[search_id] = task
        task.add_done_callback(lambda _: self._forget(search_id))
        return run_id

    def _forget(self, search_id: int) -> None:
        self._tasks.pop(search_id, None)
        self._run_ids.pop(search_id, None)

    def cancel(self, search_id: int) -> bool:
        task = self._tasks.get(search_id)
        if not task:
            return False
        task.cancel()
        return True

    # ------------------------------------------------------------------
    # The run itself
    # ------------------------------------------------------------------

    async def _execute(self, search: dict, run_id: int) -> None:
        search_id = search["id"]
        outcome = RunOutcome(search_id, run_id, "running")
        progress = {
            "stage": "starting", "sources": {}, "warnings": [],
            "evaluated": 0, "to_evaluate": 0, "new": 0, "price_drops": 0,
        }

        def publish(**changes) -> None:
            progress.update(changes)
            self.store.update_run(run_id, progress=progress)
            self.hub.publish(search_id, {"type": "progress", "run_id": run_id, "progress": progress})

        try:
            criteria = Criteria.model_validate(search["criteria"])
            started = now()

            publish(stage="scanning")
            area = await self._find_area(criteria, progress)
            scans = await self._scan_sources(criteria, area, progress, publish)

            publish(stage="saving")
            self._save_listings(search_id, scans, outcome)
            progress["new"] = len(outcome.new_keys)
            progress["price_drops"] = len(outcome.price_drops)

            publish(stage="scoring")
            await self._score_all(search, criteria, progress, publish)

            for name, (result, _) in scans.items():
                if result and result.complete:
                    seen = {listing.key for listing in result.listings}
                    self.store.mark_removed(search_id, name, seen, started)

            failed = [name for name, (_, error) in scans.items() if error]
            if scans and len(failed) == len(scans):
                outcome.status = "failed"
            elif failed:
                outcome.status = "partial"
            else:
                outcome.status = "completed"
            publish(stage="done")
            self.store.update_run(run_id, status=outcome.status, finished=True)

        except asyncio.CancelledError:
            outcome.status = "cancelled"
            self.store.update_run(run_id, status="cancelled", progress=progress, finished=True)
            raise
        except Exception as error:  # a bug or bad data: record it rather than leaving the run "running"
            outcome.status = "failed"
            self.store.update_run(run_id, status="failed", error=str(error), progress=progress, finished=True)
        finally:
            self.hub.publish(search_id, {"type": "finished", "run_id": run_id, "status": outcome.status})
            if self.on_finished and outcome.status in ("completed", "partial"):
                await self.on_finished(outcome)

    # ---- step 1: scan ------------------------------------------------

    async def _find_area(self, criteria: Criteria, progress: dict):
        """Turn the place the renter named (maybe a street address) into postcode areas portals understand."""
        if criteria.all_london or not criteria.location:
            return None
        area = await self.geocoder.area_hints(criteria.location, criteria.max_distance_km)
        if area is None:
            progress["warnings"].append(
                f"Could not place “{criteria.location}” on the map, so portals were searched by the name as typed")
        return area

    async def _scan_sources(self, criteria: Criteria, area, progress: dict, publish):
        """Scan every portal that applies. One portal failing never stops the others."""
        results: dict[str, tuple] = {}

        async def scan_one(source: Source) -> None:
            state = {"status": "scanning", "count": 0, "complete": False, "message": ""}
            progress["sources"][source.name] = state

            async def on_page(name: str, count: int) -> None:
                state["count"] = count
                publish()

            try:
                result = await source.scan(criteria, self.http, on_page, area)
                state.update(status="done", count=len(result.listings), complete=result.complete, message=result.note)
                results[source.name] = (result, None)
            except SourceBlocked as error:
                state.update(status="blocked", message=str(error))
                results[source.name] = (None, str(error))
            except SourceBroken as error:
                state.update(status="broken", message=str(error))
                results[source.name] = (None, str(error))
            publish()

        applicable = [source for source in self.sources.values() if source.applies_to(criteria)]
        await asyncio.gather(*(scan_one(source) for source in applicable))

        return results

    # ---- step 2: save ------------------------------------------------

    def _save_listings(self, search_id: int, scans: dict, outcome: RunOutcome) -> None:
        for result, _ in scans.values():
            if result is None:
                continue  # that portal failed; nothing to save
            for listing in result.listings:
                self._keep_earlier_details(listing)
                is_new_listing, previous_price = self.store.upsert_listing(
                    listing.key, listing.portal, listing.source_id, listing.model_dump(), _content_hash(listing),
                )
                is_new_here = self.store.touch_sighting(search_id, listing.key)
                if is_new_here:
                    outcome.new_keys.append(listing.key)
                if (
                    previous_price and listing.price_pcm
                    and previous_price - listing.price_pcm >= MIN_PRICE_DROP_GBP
                ):
                    outcome.price_drops.append((listing.key, previous_price, listing.price_pcm))

    def _keep_earlier_details(self, listing: Listing) -> None:
        """Search pages only carry a teaser. Don't lose a full description we already fetched."""
        stored = self.store.get_listing(listing.key)
        if not stored:
            return
        if len(stored.get("description", "")) > len(listing.description):
            listing.description = stored["description"]
        listing.furnishing = listing.furnishing or stored.get("furnishing")
        listing.available = listing.available or stored.get("available")
        listing.features = listing.features or stored.get("features", [])
        if listing.lat is None:
            listing.lat, listing.lon = stored.get("lat"), stored.get("lon")

    # ---- step 3: score -----------------------------------------------

    async def _score_all(self, search: dict, criteria: Criteria, progress: dict, publish) -> None:
        """Evaluate every current listing of this search whose evaluation is out of date."""
        search_id = search["id"]
        threshold = search["threshold"]
        centre = await self._locate_centre(criteria, progress)

        stale = []
        for sighting in self.store.sightings_for(search_id):
            if sighting["removed_at"]:
                continue
            listing = Listing.model_validate({k: v for k, v in sighting["data"].items() if not k.startswith("_")})
            key = evaluation_key(listing, search["version"], threshold)
            if sighting["eval_key"] != key:
                stale.append((listing, key))

        # Newest first, so the bounded Claude budget goes to the freshest listings.
        stale.sort(key=lambda pair: pair[0].added or "", reverse=True)
        publish(to_evaluate=len(stale))

        budget = _Budget(geocodes=MAX_GEOCODES_PER_RUN, analyses=config.MAX_LLM_LISTINGS)
        for done, (listing, key) in enumerate(stale, start=1):
            position = await self._position_of(listing, criteria, centre, budget)
            qualitative = await self._qualitative_for(listing, criteria, position, budget, progress)
            verdict = evaluate(listing, criteria, position, qualitative, threshold)
            self.store.set_verdict(search_id, listing.key, verdict.verdict, verdict.score, verdict.model_dump(), key)
            if done % 5 == 0 or done == len(stale):
                publish(evaluated=done)
                self.hub.publish(search_id, {"type": "results_changed"})

    async def _locate_centre(self, criteria: Criteria, progress: dict):
        """Find the search place on the map. Returns (lat, lon), 'down', or None."""
        if criteria.all_london or not criteria.location:
            return None
        result = await self.geocoder.lookup(criteria.location)
        if result.status == "ok":
            return result.lat, result.lon
        if result.status == "error":
            progress["warnings"].append("The map service (OpenStreetMap) could not be reached, so distances were skipped")
            return "down"
        progress["warnings"].append(f"Could not find “{criteria.location}” on the map, so distances were skipped")
        return None

    async def _position_of(self, listing: Listing, criteria: Criteria, centre, budget: "_Budget") -> Position:
        if centre is None:
            return Position("unset")
        if centre == "down":
            return Position("geocoder_down")

        # Cheap filters first: do not spend map lookups on listings that cannot match anyway.
        if hard_rejections(listing, criteria):
            return Position("unset")

        if listing.lat is not None and listing.lon is not None:
            return Position("ok", distance_km(*centre, listing.lat, listing.lon))

        # No exact coordinates: fall back to looking the area up, which is only approximate.
        if budget.geocodes <= 0:
            return Position("unlocatable", approximate=True)
        for query in (listing.address, listing.area):
            if not query:
                continue
            budget.geocodes -= 1
            result = await self.geocoder.lookup(query)
            if result.status == "ok":
                return Position("ok", distance_km(*centre, result.lat, result.lon),
                                approximate=result.precision != "exact")
            if result.status == "error":
                return Position("geocoder_down")
        return Position("unlocatable")

    async def _qualitative_for(
        self, listing: Listing, criteria: Criteria, position: Position, budget: "_Budget", progress: dict,
    ) -> Qualitative | None:
        """Ask Claude about the listing text, but only for listings still in the running."""
        if not extraction.needs_qualitative(criteria) or budget.assistant_down:
            return None
        if hard_rejections(listing, criteria) or position.distance_km is not None and criteria.max_distance_km \
                and position.distance_km > criteria.max_distance_km:
            return None
        if budget.analyses <= 0:
            return None

        source = self.sources.get(listing.portal)
        if source and not listing.description:
            listing = await source.enrich(listing, self.http)
            self.store.upsert_listing(
                listing.key, listing.portal, listing.source_id, listing.model_dump(), _content_hash(listing),
            )

        text = "\n".join([listing.title, listing.address, listing.description, *listing.features])
        try:
            budget.analyses -= 1
            return await extraction.analyse_listing(self.llm, criteria, text)
        except LLMUnavailable as error:
            budget.assistant_down = True
            progress["warnings"].append(f"The AI assistant was unavailable, so preferences were not checked ({error})")
            return None


@dataclass
class _Budget:
    """Limits on how much work one run may do, so a run always finishes."""

    geocodes: int
    analyses: int
    assistant_down: bool = False


def _content_hash(listing: Listing) -> str:
    return hashlib.sha256(listing.model_dump_json().encode()).hexdigest()[:16]
