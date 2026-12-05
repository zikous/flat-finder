"""The HTTP client every outside call goes through: cached, retried, limited per site."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import httpx
from hishel import AsyncSqliteStorage
from hishel.httpx import AsyncCacheTransport
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from shared.limits import Limits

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


class Blocked(Exception):
    """The site refused us (403, a challenge page, or still rate-limiting after retries)."""


class Gone(Exception):
    """The page does not exist (404 or 410)."""


class Broken(Exception):
    """The site could not be reached, or answered with something unusable."""


class _Retry(Exception):
    def __init__(self, response: httpx.Response):
        self.response = response


class SmartClient:
    """GET with a disk cache, retries with backoff, and one limit per site.

    `cache_for` is how long (seconds) an answer may be reused; None means always ask the site.
    `limit` names the resource limit to use; by default it is the site's host.
    """

    def __init__(self, cache_dir: Path, limits: Limits):
        self.limits = limits
        cache_dir.mkdir(parents=True, exist_ok=True)
        transport = httpx.AsyncHTTPTransport(http2=True, retries=1)
        storage = AsyncSqliteStorage(database_path=cache_dir / "http.db", max_size=2 * 1024**3)
        common = {"headers": BROWSER_HEADERS, "timeout": 25, "follow_redirects": True}
        self._cached = httpx.AsyncClient(transport=AsyncCacheTransport(transport, storage=storage), **common)
        self._direct = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(http2=True, retries=1), **common)

    async def close(self) -> None:
        await self._cached.aclose()
        await self._direct.aclose()

    async def get(
        self,
        url: str,
        *,
        cache_for: float | None = None,
        limit: str | None = None,
        params: dict | None = None,
        headers: dict | None = None,
    ) -> httpx.Response:
        host = urlsplit(url).netloc
        limit = limit or f"portal:{host}"

        async def attempt() -> httpx.Response:
            async with self.limits.use(limit):
                try:
                    if cache_for is None:
                        response = await self._direct.get(url, params=params, headers=headers)
                    else:
                        response = await self._cached.get(
                            url, params=params, headers=headers, extensions={"caching": {"ttl": cache_for}}
                        )
                except httpx.HTTPError as error:
                    raise Broken(f"Could not reach {host}: {error}") from error
            if response.status_code in RETRY_STATUSES:
                raise _Retry(response)
            return response

        response: httpx.Response | None = None
        try:
            async for retry in AsyncRetrying(
                retry=retry_if_exception(lambda error: isinstance(error, (_Retry, Broken))),
                wait=_wait_for_site,
                stop=stop_after_attempt(3),
                reraise=True,
            ):
                with retry:
                    response = await attempt()
        except _Retry as still_failing:
            response = still_failing.response
        assert response is not None
        return _checked(response, host)

    async def post_json(self, url: str, body: dict, *, limit: str) -> httpx.Response:
        host = urlsplit(url).netloc
        async with self.limits.use(limit):
            try:
                response = await self._direct.post(url, json=body)
            except httpx.HTTPError as error:
                raise Broken(f"Could not reach {host}: {error}") from error
        return _checked(response, host)


def _wait_for_site(state) -> float:
    """Honour Retry-After when the site sends it; otherwise back off exponentially with jitter."""
    error = state.outcome.exception() if state.outcome else None
    if isinstance(error, _Retry):
        retry_after = error.response.headers.get("retry-after", "")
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
