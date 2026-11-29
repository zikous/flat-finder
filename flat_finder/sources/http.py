"""A polite HTTP client for portals.

It does three things on top of httpx:
  1. checks robots.txt before every request,
  2. waits between requests to the same host,
  3. turns "we were blocked" and "the page changed shape" into clear errors.
"""
from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import urlsplit

import httpx

from .. import config


class SourceBlocked(Exception):
    """The portal refused us (robots.txt, 403, 429 or a bot-check page)."""


class SourceBroken(Exception):
    """The portal answered, but not with something we can read."""


class RobotsRules:
    """Minimal robots.txt reader that understands the * and $ wildcards.

    Python's urllib.robotparser ignores wildcards, and the portals here use them heavily.
    """

    def __init__(self, text: str, agent_name: str):
        self.rules: list[tuple[bool, re.Pattern, int]] = []  # (allowed, pattern, length)
        self._parse(text, agent_name.lower())

    def _parse(self, text: str, agent_name: str) -> None:
        # Collect the rules of every group, then keep the group that matches us best.
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        last_was_agent = False

        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            field, value = (part.strip() for part in line.split(":", 1))
            field = field.lower()

            if field == "user-agent":
                if not last_was_agent:
                    if agents:
                        groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
                last_was_agent = True
            elif field in ("allow", "disallow"):
                last_was_agent = False
                if value:  # an empty Disallow means "allow everything"
                    rules.append((field == "allow", value))
        if agents:
            groups.append((agents, rules))

        chosen = None
        for group_agents, group_rules in groups:
            if any(a != "*" and a in agent_name for a in group_agents):
                chosen = group_rules
                break
        if chosen is None:
            for group_agents, group_rules in groups:
                if "*" in group_agents:
                    chosen = group_rules
                    break

        for allowed, path in chosen or []:
            self.rules.append((allowed, self._to_regex(path), len(path)))

    @staticmethod
    def _to_regex(path: str) -> re.Pattern:
        ends_here = path.endswith("$")
        if ends_here:
            path = path[:-1]
        pattern = ".*".join(re.escape(piece) for piece in path.split("*"))
        return re.compile("^" + pattern + ("$" if ends_here else ""))

    def allows(self, path_and_query: str) -> bool:
        """The longest matching rule wins; Allow beats Disallow when they tie."""
        best_length = -1
        allowed = True
        for rule_allows, pattern, length in self.rules:
            if pattern.match(path_and_query):
                if length > best_length or (length == best_length and rule_allows):
                    best_length = length
                    allowed = rule_allows
        return allowed


BOT_CHECK_MARKERS = ("captcha", "are you a robot", "access denied", "unusual traffic")


class PoliteClient:
    def __init__(self, min_interval: float | None = None):
        self.min_interval = config.HOST_INTERVAL_SECONDS if min_interval is None else min_interval
        self.client = httpx.AsyncClient(
            headers={"User-Agent": config.USER_AGENT, "Accept-Language": "en-GB,en;q=0.8"},
            timeout=20,
            follow_redirects=True,
        )
        self._robots: dict[str, RobotsRules | None] = {}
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

    async def _rules_for(self, scheme: str, host: str) -> RobotsRules | None:
        if host in self._robots:
            return self._robots[host]
        await self._wait_turn(host)
        rules = None
        try:
            response = await self.client.get(f"{scheme}://{host}/robots.txt")
            if response.status_code == 200:
                rules = RobotsRules(response.text, "flat-finder-local")
        except httpx.HTTPError:
            pass  # No readable robots.txt: treat as no rules.
        self._robots[host] = rules
        return rules

    async def get(self, url: str, respect_robots: bool = True) -> httpx.Response:
        parts = urlsplit(url)
        host = parts.netloc

        if respect_robots:
            rules = await self._rules_for(parts.scheme, host)
            path = parts.path + ("?" + parts.query if parts.query else "")
            if rules and not rules.allows(path):
                raise SourceBlocked(f"{host} robots.txt does not allow {parts.path}")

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

        start_of_page = response.text[:3000].lower()
        if any(marker in start_of_page for marker in BOT_CHECK_MARKERS):
            raise SourceBlocked(f"{host} showed a bot check")
        return response
