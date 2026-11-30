"""One shared HTTP client: a pause between requests to the same site, and clear errors when a page can't be read."""

from __future__ import annotations

import asyncio
import os
import time
from urllib.parse import urlsplit

import httpx

HOST_INTERVAL_SECONDS = float(os.environ.get("FLAT_FINDER_HOST_INTERVAL", "2.5"))  # pause between requests to one site
USER_AGENT = "Mozilla/5.0 (compatible; flat-finder-local/0.1; personal use)"


class SourceBlocked(Exception):
    """The site refused us (HTTP 403, 429 or 503, or a Cloudflare challenge)."""


class SourceBroken(Exception):
    """The site answered, but not with something we can read."""


class PoliteClient:
    def __init__(self, min_interval: float | None = None):
        self.min_interval = HOST_INTERVAL_SECONDS if min_interval is None else min_interval
        self.client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-GB,en;q=0.8"},
            timeout=20,
            follow_redirects=True,
        )
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_request: dict[str, float] = {}

    async def close(self) -> None:
        await self.client.aclose()

    async def _wait_turn(self, host: str) -> None:
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._last_request.get(host, 0) + self.min_interval - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request[host] = time.monotonic()

    async def get(self, url: str) -> httpx.Response:
        parts = urlsplit(url)
        host = parts.netloc

        await self._wait_turn(host)
        try:
            response = await self.client.get(url)
        except httpx.HTTPError as error:
            raise SourceBroken(f"Could not reach {host}: {error}") from error

        if response.headers.get("cf-mitigated", "").lower() == "challenge":
            raise SourceBlocked(f"{host} showed a Cloudflare challenge")
        if response.status_code in (403, 429, 503):
            raise SourceBlocked(f"{host} answered HTTP {response.status_code}")
        if response.status_code == 404:
            raise SourceBroken(f"{host} has no page at {parts.path}")
        if response.status_code >= 400:
            raise SourceBroken(f"{host} answered HTTP {response.status_code}")
        return response
