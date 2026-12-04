"""Watches: hunt a search again on a schedule, and raise alerts for what is new.

APScheduler decides when; the job queue does the work. The first hunt of a watch only sets the baseline,
so the renter is not alerted about everything that was already there.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from core.countries import selected_country
from core.hunting.jobs import Job, Jobs
from infra.db import Database, now
from infra.events import EventBus

MIN_INTERVAL_MINUTES = 15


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


class Watcher:
    def __init__(self, db: Database, jobs: Jobs, alerts: Alerts, listing_title):
        self.db = db
        self.jobs = jobs
        self.alerts = alerts
        self.listing_title = listing_title  # key -> title, for alert messages
        self.scheduler = AsyncIOScheduler(timezone=timezone.utc)
        jobs.after.append(self.after_job)

    def start(self, country: str) -> None:
        self.scheduler.start()
        for watch in self.db.all(
            "SELECT w.* FROM watches w JOIN searches s ON s.id=w.search_id WHERE s.country=?", (country,)
        ):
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
        interval = max(MIN_INTERVAL_MINUTES, interval_minutes)
        self.db.execute(
            """INSERT INTO watches(search_id, interval_minutes, active_start, active_end) VALUES(?, ?, ?, ?)
               ON CONFLICT(search_id) DO UPDATE SET interval_minutes=excluded.interval_minutes,
               active_start=excluded.active_start, active_end=excluded.active_end""",
            (search_id, interval, active_start, active_end),
        )
        self.db.commit()
        self._schedule(self.db.one("SELECT * FROM watches WHERE search_id=?", (search_id,)))
        return self.get(search_id)

    def unwatch(self, search_id: int) -> None:
        self.db.execute("DELETE FROM watches WHERE search_id=?", (search_id,))
        self.db.commit()
        if self.scheduler.get_job(f"watch:{search_id}"):
            self.scheduler.remove_job(f"watch:{search_id}")

    def _schedule(self, watch: dict) -> None:
        self.scheduler.add_job(
            self._due,
            IntervalTrigger(minutes=watch["interval_minutes"]),
            args=[watch["search_id"]],
            id=f"watch:{watch['search_id']}",
            replace_existing=True,
            **({} if watch["baseline_done"] else {"next_run_time": datetime.now(timezone.utc) + timedelta(seconds=5)}),
        )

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
        for key, old, new in job.result.get("price_drops", []):
            self.alerts.add(
                search_id, "price_drop", f"Price drop {money(old)} → {money(new)}: {self.listing_title(key)}", key
            )


def money(amount: float) -> str:
    return selected_country().money(amount)


def _within_hours(start: str | None, end: str | None) -> bool:
    if not start or not end:
        return True
    current = datetime.now().strftime("%H:%M")
    return start <= current <= end if start <= end else current >= start or current <= end
