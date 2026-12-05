"""Watches: hunt a search again on a schedule, and raise alerts for what is new.

APScheduler decides when; the job queue does the work. The first hunt of a watch only sets the baseline,
so the renter is not alerted about everything that was already there.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from hunt.alerts import Alerts
from hunt.queue import Job, Jobs
from places.cities import city as city_named
from searches.saved import Searches
from storage.database import Database, now

MIN_INTERVAL_MINUTES = 15


class Watcher:
    def __init__(self, db: Database, jobs: Jobs, alerts: Alerts, listing_title, searches: Searches):
        self.searches = searches
        self.db = db
        self.jobs = jobs
        self.alerts = alerts
        self.listing_title = listing_title  # key -> title, for alert messages
        self.scheduler = AsyncIOScheduler(timezone=timezone.utc)
        jobs.after.append(self.after_job)

    def start(self) -> None:
        self.scheduler.start()
        for watch in self.db.all("SELECT * FROM watches"):
            self._schedule(watch)

    def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def get(self, search_id: int) -> dict | None:
        watch = self.db.one("SELECT * FROM watches WHERE search_id=?", (search_id,))
        if watch:
            planned = self.scheduler.get_job(f"watch:{search_id}") if self.scheduler.running else None
            watch["next_run"] = planned.next_run_time.isoformat() if planned and planned.next_run_time else None
        return watch

    def watch(self, search_id: int, interval_minutes: int, active_start: str | None, active_end: str | None) -> dict:
        if not self.searches.get(search_id).ready:
            raise ValueError("Answer the open questions first: this search can't be watched yet")
        interval = max(MIN_INTERVAL_MINUTES, interval_minutes)
        self.db.execute(
            """INSERT INTO watches(search_id, interval_minutes, active_start, active_end) VALUES(?, ?, ?, ?)
               ON CONFLICT(search_id) DO UPDATE SET interval_minutes=excluded.interval_minutes,
               active_start=excluded.active_start, active_end=excluded.active_end""",
            (search_id, interval, active_start, active_end),
        )
        self.db.commit()
        watch = self.get(search_id)
        assert watch is not None
        watch["next_run"] = self._schedule(watch).isoformat()
        return watch

    def unwatch(self, search_id: int) -> None:
        self.db.execute("DELETE FROM watches WHERE search_id=?", (search_id,))
        self.db.commit()
        if self.scheduler.get_job(f"watch:{search_id}"):
            self.scheduler.remove_job(f"watch:{search_id}")

    def _schedule(self, watch: dict) -> datetime:
        trigger = IntervalTrigger(minutes=watch["interval_minutes"])
        delay = timedelta(minutes=watch["interval_minutes"]) if watch["baseline_done"] else timedelta(seconds=5)
        first_run = datetime.now(timezone.utc) + delay
        self.scheduler.add_job(
            self._due,
            trigger,
            args=[watch["search_id"]],
            id=f"watch:{watch['search_id']}",
            replace_existing=True,
            next_run_time=first_run,
        )
        return first_run

    async def _due(self, search_id: int) -> None:
        watch = self.db.one("SELECT * FROM watches WHERE search_id=?", (search_id,))
        if not watch or not _within_hours(watch["active_start"], watch["active_end"]):
            return
        self.jobs.enqueue("hunt", {"search_id": search_id}, dedupe_key=f"hunt:{search_id}", trigger="watch")

    async def after_job(self, job: Job) -> None:
        if job.kind != "hunt" or job.status != "done" or not job.result:
            return
        search_id = job.payload["search_id"]
        watch = self.db.one("SELECT * FROM watches WHERE search_id=?", (search_id,))
        if not watch:
            return
        self.db.execute("UPDATE watches SET last_run=? WHERE search_id=?", (now(), search_id))
        if not watch["baseline_done"]:
            self.db.execute("UPDATE watches SET baseline_done=1 WHERE search_id=?", (search_id,))
            self.db.commit()
            return
        for key in job.result.get("new_matches", []):
            self.alerts.add(search_id, "new_match", f"New match: {self.listing_title(key)}", key)
        wishlist = self.searches.get(search_id).wishlist
        money = city_named(wishlist.city if wishlist else None).money
        for key, old, new in job.result.get("price_drops", []):
            title = self.listing_title(key)
            self.alerts.add(search_id, "price_drop", f"Price drop {money(old)} → {money(new)}: {title}", key)


def _within_hours(start: str | None, end: str | None) -> bool:
    if not start or not end:
        return True
    current = datetime.now().strftime("%H:%M")
    return start <= current <= end if start <= end else current >= start or current <= end
