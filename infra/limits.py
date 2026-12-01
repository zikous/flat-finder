"""Named limits on shared resources: how often and how many at once.

Every piece of outside work (a portal page, a photo, a map lookup, a commute, the assistant) goes through
the limit of the resource it uses. Two hunts running together therefore share one budget per site.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from aiolimiter import AsyncLimiter

# name: (requests, per seconds, at most this many at once)
DEFAULTS = {
    "portal": (1, 1.5, 2),  # per portal host
    "photo": (10, 1, 8),
    "postcodes": (20, 1, 6),
    "photon": (2, 1, 2),
    "nominatim": (1, 1.1, 1),  # Nominatim's usage policy: at most one request a second
    "ons": (5, 1, 2),
    "transit": (2, 1, 2),  # Transitous is a free community service: keep it gentle
    "assistant": (100, 1, 3),  # hunts' readings; only the number at once matters here
    "assistant-now": (100, 1, 2),  # what the renter is waiting for on the screen (reading a brief)
}


class Limits:
    def __init__(self, overrides: dict[str, tuple[float, float, int]] | None = None):
        self._config = {**DEFAULTS, **(overrides or {})}
        self._rates: dict[str, AsyncLimiter] = {}
        self._slots: dict[str, asyncio.Semaphore] = {}

    def _family(self, name: str) -> str:
        return name.split(":", 1)[0]  # "portal:www.rightmove.co.uk" uses the "portal" settings

    @asynccontextmanager
    async def use(self, name: str):
        """Wait for a free slot and the rate limit of `name`, then hold the slot."""
        if name not in self._rates:
            rate, period, slots = self._config.get(self._family(name), (5, 1, 4))
            self._rates[name] = AsyncLimiter(rate, period)
            self._slots[name] = asyncio.Semaphore(slots)
        async with self._slots[name]:
            async with self._rates[name]:
                pass  # the rate limit is about starting requests, not about holding them
            yield

    def busy(self, name: str) -> bool:
        slots = self._slots.get(name)
        return bool(slots and slots.locked())
