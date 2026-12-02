"""One stream of live events for the whole app: hunt progress, listings as they are judged, alerts...

The web app listens with a single EventSource. Events carry an increasing id and the last few hundred are
kept, so a browser that reconnects (with Last-Event-ID) misses nothing.
"""

from __future__ import annotations

import asyncio
import itertools
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

KEEP_EVENTS = 500
FAST_EVENT_GAP_SECONDS = 0.25  # frequent events (progress) are sent at most 4 times a second


@dataclass
class Event:
    id: int
    type: str  # "hunt.progress", "hunt.listing", "job.finished", "alert.new", "assistant.status"...
    data: dict[str, Any] = field(default_factory=dict)


class EventBus:
    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self._recent: deque[Event] = deque(maxlen=KEEP_EVENTS)
        self._listeners: set[asyncio.Queue[Event]] = set()
        self._held: dict[str, tuple[str, dict]] = {}  # coalesce key -> latest (type, data) not yet sent
        self._quiet_until: dict[str, float] = {}

    def publish(self, type: str, data: dict | None = None, coalesce: str | None = None) -> None:
        """Send an event. With `coalesce`, bursts with the same key collapse into the latest one."""
        data = data or {}
        if coalesce is None:
            self._send(type, data)
            return

        loop = asyncio.get_running_loop()
        if loop.time() >= self._quiet_until.get(coalesce, 0):
            self._send(type, data)
            self._quiet_until[coalesce] = loop.time() + FAST_EVENT_GAP_SECONDS
            return
        if coalesce not in self._held:
            loop.call_at(self._quiet_until[coalesce], self._release, coalesce)
        self._held[coalesce] = (type, data)

    def forget(self, coalesce: str) -> None:
        """Drop a held event, so nothing stale (a last progress report) arrives after what replaced it."""
        self._held.pop(coalesce, None)

    def _release(self, coalesce: str) -> None:
        held = self._held.pop(coalesce, None)
        if held:
            self._send(*held)
            self._quiet_until[coalesce] = asyncio.get_running_loop().time() + FAST_EVENT_GAP_SECONDS

    def _send(self, type: str, data: dict) -> None:
        event = Event(next(self._ids), type, data)
        self._recent.append(event)
        for queue in self._listeners:
            queue.put_nowait(event)

    async def listen(self, after: int | None = None) -> AsyncIterator[Event]:
        """Live events as they happen. A listener coming back (`after` = the last id it saw) first gets
        what it missed."""
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self._listeners.add(queue)
        try:
            missed = [event for event in self._recent if after is not None and event.id > after]
            for event in missed:
                yield event
            while True:
                yield await queue.get()
        finally:
            self._listeners.discard(queue)
