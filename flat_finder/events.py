"""Tiny in-process publish/subscribe so the browser can follow a run live (server-sent events)."""
from __future__ import annotations

import asyncio


class EventHub:
    def __init__(self) -> None:
        self._subscribers: dict[int, set[asyncio.Queue]] = {}

    def subscribe(self, search_id: int) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(search_id, set()).add(queue)
        return queue

    def unsubscribe(self, search_id: int, queue: asyncio.Queue) -> None:
        self._subscribers.get(search_id, set()).discard(queue)

    def publish(self, search_id: int, event: dict) -> None:
        for queue in self._subscribers.get(search_id, set()):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass  # A slow browser tab just misses an update; the next one carries the state.
