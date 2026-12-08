"""Watches: hunt a search again on a schedule, and raise alerts for what is new.

APScheduler decides when; the job queue does the work. The first hunt of a watch only sets the baseline,
so the renter is not alerted about everything that was already there.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from db import Database, now
from events import EventBus
from hunt.queue import Job, Jobs
from searches.saved import Searches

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

    def watch(self, search_id: int, interval_minutes: int) -> dict:
        if not self.searches.get(search_id).ready:
            raise ValueError("Answer the open questions first: this search can't be watched yet")
        interval = max(MIN_INTERVAL_MINUTES, interval_minutes)
        self.db.execute(
            """INSERT INTO watches(search_id, interval_minutes) VALUES(?, ?)
               ON CONFLICT(search_id) DO UPDATE SET interval_minutes=excluded.interval_minutes""",
            (search_id, interval),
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
        if self.db.one("SELECT 1 FROM watches WHERE search_id=?", (search_id,)):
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
        for key, old, new in job.result.get("price_drops", []):
            self.alerts.add(search_id, "price_drop", f"Price drop £{old:,} → £{new:,}: {self.listing_title(key)}", key)


# --- Alerts ---


class Alerts:
    def __init__(self, db: Database, events: EventBus):
        self.db = db
        self.events = events

    def add(self, search_id: int, kind: str, message: str, listing_key: str | None = None) -> None:
        cursor = self.db.execute(
            "INSERT INTO alerts(search_id, listing_key, kind, message, created_at) VALUES(?, ?, ?, ?, ?)",
            (search_id, listing_key, kind, message, now()),
        )
        self.db.commit()
        alert = self.db.one("SELECT * FROM alerts WHERE id=?", (cursor.lastrowid,))
        self.events.publish("alert.new", alert)

    def recent(self, search_id: int | None = None, limit: int = 30) -> list[dict]:
        if search_id is None:
            return self.db.all("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
        return self.db.all("SELECT * FROM alerts WHERE search_id=? ORDER BY id DESC LIMIT ?", (search_id, limit))

    def unseen(self) -> dict[int, int]:
        rows = self.db.all("SELECT search_id, COUNT(*) AS n FROM alerts WHERE seen=0 GROUP BY search_id")
        return {row["search_id"]: row["n"] for row in rows}

    def mark_seen(self, search_id: int | None = None) -> None:
        if search_id is None:
            self.db.execute("UPDATE alerts SET seen=1 WHERE seen=0")
        else:
            self.db.execute("UPDATE alerts SET seen=1 WHERE seen=0 AND search_id=?", (search_id,))
        self.db.commit()
        self.events.publish("alert.seen", {"search_id": search_id})

    def list_alerts(self, search_id: int | None = None) -> dict:
        """Recent alerts (new matches, price drops), and how many are unseen per search."""
        return {"items": self.recent(search_id), "unseen": self.unseen()}
