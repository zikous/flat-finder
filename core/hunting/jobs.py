"""Work that outlives a click: hunts, reading one listing, checking one listing now...

Jobs live in SQLite, so they survive a restart: a job that was running when the app stopped is marked
"interrupted" and queued again (it resumes fast, because everything already learned is cached). The
dispatcher runs the most urgent job first (what the renter asked for before what a watch scheduled) with a
cap per kind, and publishes every change on the event bus.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel

from infra.db import Database, now
from infra.events import EventBus

log = logging.getLogger(__name__)

Status = Literal["queued", "running", "done", "failed", "cancelled", "interrupted"]
Trigger = Literal["user", "watch", "background"]
PRIORITY = {"user": 20, "watch": 10, "background": 0}
AT_ONCE = {"hunt": 2}  # other kinds: 4 at once
FINISHED = ("done", "failed", "cancelled", "interrupted")


class Job(BaseModel):
    id: int
    kind: str
    payload: dict
    status: Status
    trigger: Trigger
    priority: int
    progress: dict = {}
    result: dict | None = None
    error: str | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


Report = Callable[[dict], None]
Handler = Callable[[Job, Report], Awaitable[dict]]


class Jobs:
    def __init__(self, db: Database, events: EventBus, country: str):
        self.country = country
        self.db = db
        self.events = events
        self._handlers: dict[str, Handler] = {}
        self._running: dict[int, asyncio.Task] = {}
        self._waiters: dict[int, list[asyncio.Future]] = {}
        self._wake = asyncio.Event()
        self._loop: asyncio.Task | None = None
        self._stopping = False
        self.after: list[Callable[[Job], Awaitable[None]]] = []  # called when any job finishes

    def handle(self, kind: str, handler: Handler) -> None:
        self._handlers[kind] = handler

    # --- reading -------------------------------------------------------------------------------------------------

    def _from_row(self, row: dict) -> Job:
        return Job(
            **{
                **row,
                "payload": json.loads(row["payload"]),
                "progress": json.loads(row["progress"]),
                "result": json.loads(row["result"]) if row["result"] else None,
            }
        )

    def get(self, job_id: int) -> Job | None:
        row = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        return self._from_row(row) if row else None

    def latest(self, dedupe_key: str) -> Job | None:
        row = self.db.one("SELECT * FROM jobs WHERE dedupe_key=? ORDER BY id DESC LIMIT 1", (dedupe_key,))
        return self._from_row(row) if row else None

    def active(self) -> list[Job]:
        rows = self.db.all("SELECT * FROM jobs WHERE status IN ('queued', 'running') ORDER BY id")
        return [self._from_row(row) for row in rows]

    # --- changing ------------------------------------------------------------------------------------------------

    def enqueue(self, kind: str, payload: dict, dedupe_key: str | None = None, trigger: Trigger = "user") -> Job:
        """Queue a job. With a dedupe key, an identical job that is already queued or running is returned instead."""
        if dedupe_key:
            existing = self.db.one(
                "SELECT * FROM jobs WHERE dedupe_key=? AND status IN ('queued', 'running') ORDER BY id DESC LIMIT 1",
                (dedupe_key,),
            )
            if existing:
                return self._from_row(existing)
        cursor = self.db.execute(
            """INSERT INTO jobs(kind, payload, dedupe_key, priority, status, trigger, created_at)
               VALUES(?, ?, ?, ?, 'queued', ?, ?)""",
            (kind, json.dumps(payload), dedupe_key, PRIORITY[trigger], trigger, now()),
        )
        self.db.commit()
        job = self.get(cursor.lastrowid)
        self.events.publish("job.queued", job.model_dump())
        self._wake.set()
        return job

    def cancel(self, job_id: int) -> bool:
        job = self.get(job_id)
        if job is None or job.status in FINISHED:
            return False
        if job.id in self._running:
            self._running[job.id].cancel()
        else:
            self._set(job.id, status="cancelled", finished_at=now())
            self._finished(job.id)
        return True

    async def wait(self, job_id: int, timeout: float) -> Job | None:
        """The job once it has finished, or as it is after `timeout` seconds."""
        job = self.get(job_id)
        if job is None or job.status in FINISHED:
            return job
        future = asyncio.get_running_loop().create_future()
        self._waiters.setdefault(job_id, []).append(future)
        try:
            await asyncio.wait_for(asyncio.shield(future), timeout)
        except TimeoutError:
            pass
        return self.get(job_id)

    # --- running -------------------------------------------------------------------------------------------------

    def start(self) -> None:
        interrupted = self._for_country("running")
        for row in interrupted:
            job = self._from_row(row)
            self._set(job.id, status="interrupted", finished_at=now(), error="The app stopped while this was running")
            self.enqueue(job.kind, job.payload, row["dedupe_key"], job.trigger)
        self._loop = asyncio.create_task(self._dispatch())

    async def stop(self) -> None:
        self._stopping = True  # running jobs stay "running", so the next start resumes them
        if self._loop:
            self._loop.cancel()
        for task in list(self._running.values()):
            task.cancel()
        await asyncio.gather(*self._running.values(), return_exceptions=True)

    async def _dispatch(self) -> None:
        while True:
            self._wake.clear()
            for job in self._next_jobs():
                self._running[job.id] = asyncio.create_task(self._run(job))
            await self._wake.wait()

    def _for_country(self, status: str) -> list[dict]:
        return self.db.all(
            """SELECT j.* FROM jobs j JOIN searches s ON s.id=json_extract(j.payload, '$.search_id')
               WHERE j.status=? AND s.country=? ORDER BY j.priority DESC, j.id""",
            (status, self.country),
        )

    def _next_jobs(self) -> list[Job]:
        running_kinds: dict[str, int] = {}
        for job_id in self._running:
            job = self.get(job_id)
            if job:
                running_kinds[job.kind] = running_kinds.get(job.kind, 0) + 1
        rows = self._for_country("queued")
        chosen = []
        for row in rows:
            job = self._from_row(row)
            if running_kinds.get(job.kind, 0) < AT_ONCE.get(job.kind, 4):
                running_kinds[job.kind] = running_kinds.get(job.kind, 0) + 1
                chosen.append(job)
        return chosen

    async def _run(self, job: Job) -> None:
        self._set(job.id, status="running", started_at=now())
        self.events.publish("job.started", {"id": job.id, "kind": job.kind, "payload": job.payload})

        def report(progress: dict) -> None:
            self._set(job.id, progress=json.dumps(progress))
            self.events.publish(
                "job.progress",
                {"id": job.id, "kind": job.kind, "payload": job.payload, "progress": progress},
                coalesce=f"job:{job.id}",
            )

        try:
            handler = self._handlers[job.kind]
            result = await handler(job, report)
            self._set(job.id, status="done", result=json.dumps(result), finished_at=now())
        except asyncio.CancelledError:
            if self._stopping:
                return
            self._set(job.id, status="cancelled", finished_at=now())
        except Exception as error:  # a bug or bad data: record it, never leave the job "running"
            log.exception("Job %s (%s) failed", job.id, job.kind)
            self._set(job.id, status="failed", error=str(error) or type(error).__name__, finished_at=now())
        self._running.pop(job.id, None)
        self._finished(job.id)
        self._wake.set()

    def _finished(self, job_id: int) -> None:
        self.events.forget(f"job:{job_id}")  # a held progress report would make it look running again
        job = self.get(job_id)
        self.events.publish("job.finished", job.model_dump())
        for future in self._waiters.pop(job_id, []):
            if not future.done():
                future.set_result(None)
        for callback in self.after:
            asyncio.ensure_future(callback(job))

    def _set(self, job_id: int, **columns) -> None:
        assignments = ", ".join(f"{name}=?" for name in columns)
        self.db.execute(f"UPDATE jobs SET {assignments} WHERE id=?", (*columns.values(), job_id))
