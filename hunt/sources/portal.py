"""What every property portal has in common, and the helpers their parsers share.

A portal belongs to one city and is searched one area at a time (in the UK a postcode district, e.g. "SW9"),
page by page, so a hunt can start judging the first page while the next ones load. A `citywide` portal has no
area search: it is scanned once per hunt, with the area "*". `open` reads a listing's own page for the full
description, every photo in full size, the floorplan and the size.
"""

from __future__ import annotations

import html
import json
import os
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from pydantic import BaseModel

from homes.listings import Furnishing, Listing
from places.cities import CityName
from utils.http_client import Broken, Limit, SmartClient

PAGES_PER_AREA = int(os.environ.get("FLAT_FINDER_PAGES_PER_AREA", "2"))
SEARCH_PAGE_CACHE_SECONDS = 10 * 60
DETAIL_PAGE_CACHE_SECONDS = 24 * 3600
WEEKS_PER_MONTH = 52 / 12


class ScanFilters(BaseModel):
    """What a portal can filter on itself. Everything else is judged by us."""

    max_rent: int | None = None
    min_rent: int | None = None
    min_bedrooms: int | None = None
    max_bedrooms: int | None = None
    homes: bool = True  # whole homes are wanted
    rooms: bool = False  # rooms in shared homes are wanted (as well as, or instead of, whole homes)


class Page(BaseModel):
    listings: list[Listing]
    last: bool  # no more pages for this area


CITYWIDE = "*"  # the one "area" a citywide portal is scanned with


class Portal:
    name = "portal"
    label = "Portal"
    city: CityName = "london"
    citywide = False  # True: it cannot search by area, so it is scanned once for the whole city

    def __init__(self, http: SmartClient):
        self.http = http

    def supports(self, filters: ScanFilters) -> bool:
        return filters.homes

    def scan(self, filters: ScanFilters, area: str) -> AsyncIterator[Page]:
        """Each page of results for one area (an async generator in every portal)."""
        raise NotImplementedError

    async def open(self, listing: Listing) -> Listing:
        """Read the listing's own page. Default: nothing more to learn."""
        listing.detailed = True
        return listing

    async def page(self, url: str, detail: bool = False) -> str:
        cache_for = DETAIL_PAGE_CACHE_SECONDS if detail else SEARCH_PAGE_CACHE_SECONDS
        limit = Limit(f"portal:{urlsplit(url).netloc}", 1, 1.5, 2)  # one request every 1.5 s, two at a time, per site
        return (await self.http.get(url, cache_for=cache_for, limit=limit)).text


def next_data(html: str, portal: str) -> dict:
    """The JSON a Next.js page embeds in its __NEXT_DATA__ script."""
    match = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    if not match:
        raise Broken(f"{portal} page had no embedded data (its layout may have changed)")
    try:
        return json.loads(match.group(1))["props"]["pageProps"]
    except (ValueError, KeyError) as error:
        raise Broken(f"{portal} returned unreadable page data") from error


def monthly_rent(amount: float, period: str) -> int:
    """A rent quoted per week, month, quarter or year, in pounds per calendar month."""
    period = (period or "").lower()
    if period.startswith(("pw", "week")):
        return round(amount * WEEKS_PER_MONTH)
    if period.startswith(("pq", "quarter")):
        return round(amount / 3)
    if period.startswith(("pa", "year", "annual")):
        return round(amount / 12)
    return round(amount)


def money(text: str) -> float | None:
    match = re.search(r"([\d,]+(?:\.\d+)?)", text or "")
    return float(match.group(1).replace(",", "")) if match else None


def furnishing_in(text: str) -> Furnishing | None:
    """Portals mostly bury furnishing in free text. None when the text is silent or offers both."""
    lowered = (text or "").lower()
    if "part furnished" in lowered or "part-furnished" in lowered:
        return "part-furnished"
    unfurnished = "unfurnished" in lowered
    furnished = bool(re.search(r"(?<!un)furnished", lowered))
    if unfurnished == furnished:
        return None
    return "unfurnished" if unfurnished else "furnished"


def days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def uk_date(text: str) -> str | None:
    """'12/12/2026' or '11 Jan 2027' -> '2026-12-12'."""
    for pattern in ("%d/%m/%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text.strip(), pattern).date().isoformat()
        except ValueError:
            continue
    return None


def strip_tags(text: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>", "\n", text or "")
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
