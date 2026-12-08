"""The HTTP client every outside call goes through: cached, retried, limited per site."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from aiolimiter import AsyncLimiter
from hishel import AsyncSqliteStorage
from hishel.httpx import AsyncCacheTransport
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    retry_if_result,
    stop_after_attempt,
    wait_exponential_jitter,
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
}
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_WAIT_SECONDS = 20


@dataclass(frozen=True)
class Limit:
    """How hard one outside service may be used: `requests` per `per` seconds, `at_once` at the same time.
    Calls that name the same limit share it, however many hunts make them."""

    name: str
    requests: float
    per: float
    at_once: int
    timeout: float = 25  # seconds to wait for an answer
    attempts: int = 3  # tries before giving up


class Blocked(Exception):
    """The site refused us (403, a challenge page, or still rate-limiting after retries)."""


class Gone(Exception):
    """The page does not exist (404 or 410)."""


class Broken(Exception):
    """The site could not be reached, or answered with something unusable."""


class SmartClient:
    """GET with a disk cache, retries with backoff, and one limit per site.

    `cache_for` is how long (seconds) an answer may be reused; None means always ask the site.
    `limit` is the service's own limit; without one, calls to the same host share a modest default.
    """

    def __init__(self, cache_dir: Path):
        self._gates: dict[str, tuple[AsyncLimiter, asyncio.Semaphore]] = {}
        cache_dir.mkdir(parents=True, exist_ok=True)
        transport = httpx.AsyncHTTPTransport(http2=True, retries=1)
        storage = AsyncSqliteStorage(database_path=cache_dir / "http.db", max_size=2 * 1024**3)
        common = {"headers": BROWSER_HEADERS, "timeout": 25, "follow_redirects": True}
        self._cached = httpx.AsyncClient(transport=AsyncCacheTransport(transport, storage=storage), **common)
        self._direct = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(http2=True, retries=1), **common)

    @asynccontextmanager
    async def _slot(self, limit: Limit):
        """Wait for a free slot and for the rate limit, then hold the slot. The rate limit is about starting
        requests, not about holding them."""
        if limit.name not in self._gates:
            self._gates[limit.name] = (AsyncLimiter(limit.requests, limit.per), asyncio.Semaphore(limit.at_once))
        limiter, slots = self._gates[limit.name]
        async with slots:
            async with limiter:
                pass
            yield

    async def close(self) -> None:
        await self._cached.aclose()
        await self._direct.aclose()

    async def get(
        self,
        url: str,
        *,
        cache_for: float | None = None,
        limit: Limit | None = None,
        params: dict | None = None,
        headers: dict | None = None,
    ) -> httpx.Response:
        host = urlsplit(url).netloc
        limit = limit or Limit(f"host:{host}", 5, 1, 4)

        async def attempt() -> httpx.Response:
            async with self._slot(limit):
                try:
                    if cache_for is None:
                        return await self._direct.get(url, params=params, headers=headers, timeout=limit.timeout)
                    return await self._cached.get(
                        url,
                        params=params,
                        headers=headers,
                        timeout=limit.timeout,
                        extensions={"caching": {"ttl": cache_for}},
                    )
                except httpx.HTTPError as error:
                    raise Broken(f"Could not reach {host}: {error}") from error

        retrying = AsyncRetrying(
            retry=retry_if_exception_type(Broken)
            | retry_if_result(lambda response: response.status_code in RETRY_STATUSES),
            wait=_wait_for_site,
            stop=stop_after_attempt(limit.attempts),
            retry_error_callback=_last_answer,
        )
        return _checked(await retrying(attempt), host)

    async def post_json(self, url: str, body: dict, *, limit: Limit) -> httpx.Response:
        host = urlsplit(url).netloc
        async with self._slot(limit):
            try:
                response = await self._direct.post(url, json=body)
            except httpx.HTTPError as error:
                raise Broken(f"Could not reach {host}: {error}") from error
        return _checked(response, host)


def _last_answer(state) -> httpx.Response:
    """Still failing after the last attempt: judge the last answer (or raise its error)."""
    assert state.outcome is not None
    return state.outcome.result()


def _wait_for_site(state) -> float:
    """Honour Retry-After when the site sends it; otherwise back off exponentially with jitter."""
    response = state.outcome.result() if state.outcome and not state.outcome.failed else None
    if response is not None:
        retry_after = response.headers.get("retry-after", "")
        if retry_after.isdigit():
            return min(float(retry_after), MAX_RETRY_WAIT_SECONDS)
    return wait_exponential_jitter(initial=1, max=MAX_RETRY_WAIT_SECONDS)(state)


def _checked(response: httpx.Response, host: str) -> httpx.Response:
    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        raise Blocked(f"{host} showed a bot challenge")
    if response.status_code in (401, 403, 429):
        raise Blocked(f"{host} refused the request (HTTP {response.status_code})")
    if response.status_code in (404, 410):
        raise Gone(f"{host} has no page at {response.url.path}")
    if response.status_code >= 400:
        raise Broken(f"{host} answered HTTP {response.status_code}")
    return response
