"""Scheduled watches and desktop notifications.

The scheduler is one asyncio loop in the main process. It wakes up every 30 seconds, starts any watch
that is due, and — after each run — decides what deserves a notification. Scoring lives in
matching.py; this module only decides what to tell the renter.
"""
from __future__ import annotations

import asyncio
import platform
import shutil
from datetime import datetime, timedelta, timezone

from .search import MIN_PRICE_DROP_GBP, RunInProgress, RunOutcome, SearchRunner
from .store import Store

TICK_SECONDS = 30


def in_active_hours(start: str | None, end: str | None, moment: datetime | None = None) -> bool:
    """True if `moment` (local time) falls inside the HH:MM window. No window means always."""
    if not start or not end:
        return True
    moment = moment or datetime.now()
    current = moment.strftime("%H:%M")
    if start <= end:
        return start <= current < end
    return current >= start or current < end  # a window that crosses midnight, like 22:00-06:00


async def send_desktop_notification(title: str, message: str) -> bool:
    """Show a native desktop notification using whatever the operating system offers."""
    system = platform.system()
    if system == "Darwin":
        script = f'display notification {_applescript(message)} with title {_applescript(title)}'
        command = ["osascript", "-e", script]
    elif system == "Linux" and shutil.which("notify-send"):
        command = ["notify-send", title, message]
    elif system == "Windows":
        command = ["powershell", "-NoProfile", "-Command",
                   f"[reflection.assembly]::loadwithpartialname('System.Windows.Forms') | Out-Null;"
                   f"$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information;"
                   f"$n.Visible = $true; $n.ShowBalloonTip(5000, '{title}', '{message}', 'Info')"]
    else:
        return False
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        return await process.wait() == 0
    except FileNotFoundError:
        return False


def _applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Watcher:
    def __init__(self, store: Store, runner: SearchRunner):
        self.store = store
        self.runner = runner
        self._loop_task: asyncio.Task | None = None
        runner.on_finished = self.after_run

    # ---- lifecycle ----------------------------------------------------

    def start(self) -> None:
        """Called once at startup. Watches live in the database, so they come back after a restart."""
        self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()

    async def _loop(self) -> None:
        while True:
            await self._start_due_runs()
            await asyncio.sleep(TICK_SECONDS)

    async def _start_due_runs(self) -> None:
        now = datetime.now(timezone.utc)
        for watch in self.store.list_watches():
            if not watch["enabled"] or not watch["next_run"]:
                continue
            if datetime.fromisoformat(watch["next_run"]) > now:
                continue
            if not in_active_hours(watch["active_start"], watch["active_end"]):
                continue
            try:
                self.runner.start(watch["search_id"], trigger="watch")
            except RunInProgress:
                pass
            except ValueError:
                pass  # the search has no valid criteria yet
            self._schedule_next(watch)

    def _schedule_next(self, watch: dict) -> None:
        next_run = datetime.now(timezone.utc) + timedelta(minutes=watch["interval_minutes"])
        self.store.update_watch(
            watch["search_id"], last_run=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            next_run=next_run.isoformat(timespec="seconds"),
        )

    # ---- managing watches ---------------------------------------------

    def set_watch(self, search_id: int, interval_minutes: int, start: str | None, end: str | None) -> dict:
        first_run = datetime.now(timezone.utc) + timedelta(minutes=interval_minutes)
        self.store.put_watch(search_id, interval_minutes, start, end, first_run.isoformat(timespec="seconds"))
        return self.store.get_watch(search_id)

    def remove_watch(self, search_id: int) -> None:
        self.store.delete_watch(search_id)

    # ---- deciding what to tell the renter ---------------------------------

    async def after_run(self, outcome: RunOutcome) -> None:
        watch = self.store.get_watch(outcome.search_id)
        if not watch:
            return

        # The first watch run only records what already exists, so the renter is not flooded.
        if not watch["baseline_done"]:
            self.store.update_watch(outcome.search_id, baseline_done=1)
            return

        search = self.store.get_search(outcome.search_id)
        messages = []

        for key in outcome.new_keys:
            sighting = self.store.get_sighting(outcome.search_id, key)
            if sighting and sighting["verdict"] == "match" and self._not_dismissed(outcome.search_id, key):
                listing = self.store.get_listing(key)
                messages.append((key, "new_match", f"New match: £{listing['price_pcm']:,} {listing['address']}"))

        for key, old, new in outcome.price_drops:
            sighting = self.store.get_sighting(outcome.search_id, key)
            if sighting and sighting["verdict"] == "match" and self._not_dismissed(outcome.search_id, key):
                if old - new >= MIN_PRICE_DROP_GBP:
                    listing = self.store.get_listing(key)
                    messages.append((key, "price_drop", f"Price drop: £{old:,} → £{new:,} {listing['address']}"))

        for key, kind, text in messages:
            self.store.add_notification(outcome.search_id, key, kind, text)
            self.store.set_notified(outcome.search_id, key, kind)

        if messages:
            title = f"Flat Finder: {search['name']}"
            body = messages[0][2] if len(messages) == 1 else f"{len(messages)} updates, e.g. {messages[0][2]}"
            await send_desktop_notification(title, body)

    def _not_dismissed(self, search_id: int, key: str) -> bool:
        row = self.store.one(
            "SELECT state FROM feedback WHERE search_id=? AND listing_key=?", (search_id, key)
        )
        return not row or row["state"] != "dismissed"
