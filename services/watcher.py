"""Alerts: re-run a search on a schedule, and note new matches and price drops for the web app to show."""

from __future__ import annotations

from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from services.runner import RunInProgress, RunOutcome, SearchRunner
from store import Store


def in_active_hours(start: str | None, end: str | None, moment: datetime | None = None) -> bool:
    """True if `moment` (local time) falls inside the HH:MM window. No window means always."""
    if not start or not end:
        return True
    current = (moment or datetime.now()).strftime("%H:%M")
    if start <= end:
        return start <= current < end
    return current >= start or current < end  # a window that crosses midnight, like 22:00-06:00


class Watcher:
    def __init__(self, store: Store, runner: SearchRunner):
        self.store = store
        self.runner = runner
        self.scheduler = AsyncIOScheduler()
        runner.on_finished = self.after_run

    def start(self) -> None:
        """Watches live in the database, so they come back after a restart."""
        for watch in self.store.list_watches():
            self.schedule(watch["search_id"], watch["interval_minutes"])
        self.scheduler.start()

    async def stop(self) -> None:
        self.scheduler.shutdown(wait=False)

    def schedule(self, search_id: int, interval_minutes: int) -> None:
        self.scheduler.add_job(
            self._run,
            IntervalTrigger(minutes=interval_minutes),
            args=[search_id],
            id=f"watch-{search_id}",
            replace_existing=True,
        )

    def unschedule(self, search_id: int) -> None:
        if self.scheduler.get_job(f"watch-{search_id}"):
            self.scheduler.remove_job(f"watch-{search_id}")

    async def _run(self, search_id: int) -> None:
        watch = self.store.get_watch(search_id)
        if not watch or not in_active_hours(watch["active_start"], watch["active_end"]):
            return
        try:
            self.runner.start(search_id, trigger="watch")
        except (RunInProgress, ValueError):
            pass  # already running, or the search has no valid criteria yet

        job = self.scheduler.get_job(f"watch-{search_id}")
        self.store.update_watch(
            search_id,
            last_run=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            next_run=job.next_run_time.astimezone(timezone.utc).isoformat(timespec="seconds") if job else None,
        )

    async def after_run(self, outcome: RunOutcome) -> None:
        watch = self.store.get_watch(outcome.search_id)
        if not watch:
            return

        # The first watch run only records what already exists, so the renter is not flooded.
        if not watch["baseline_done"]:
            self.store.update_watch(outcome.search_id, baseline_done=1)
            return

        for key in outcome.new_keys:
            listing = self._notifiable_match(outcome.search_id, key)
            if listing:
                self._note(
                    outcome.search_id, key, "new_match", f"New match: £{listing['price_pcm']:,} {listing['address']}"
                )

        for key, old, new in outcome.price_drops:
            listing = self._notifiable_match(outcome.search_id, key)
            if listing:
                self._note(
                    outcome.search_id, key, "price_drop", f"Price drop: £{old:,} → £{new:,} {listing['address']}"
                )

    def _note(self, search_id: int, key: str, kind: str, message: str) -> None:
        self.store.add_notification(search_id, key, kind, message)
        self.store.set_notified(search_id, key, kind)

    def _notifiable_match(self, search_id: int, key: str) -> dict | None:
        sighting = self.store.get_sighting(search_id, key)
        if sighting and sighting["verdict"] == "match" and sighting["fb_state"] != "dismissed":
            return sighting["data"]
        return None
