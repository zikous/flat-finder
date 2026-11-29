"""What every portal source has in common."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from models import AreaHints, Criteria, Listing
from providers.fetch import PoliteClient, SourceBroken

MAX_PAGES = int(os.environ.get("FLAT_FINDER_MAX_PAGES", "4"))  # pages fetched per portal per run
WEEKS_PER_MONTH = 52 / 12
KM_PER_MILE = 1.609344


@dataclass
class ScanResult:
    """What one portal returned for one search."""

    listings: list[Listing] = field(default_factory=list)
    # True only if we walked every page the portal has. A capped or interrupted scan is not complete,
    # and listings missing from an incomplete scan must not be marked as removed.
    complete: bool = False
    note: str = ""


# Called after each page with (portal name, listings so far) so the UI can show live progress.
PageCallback = Callable[[str, int], Awaitable[None]]


class Source:
    name = "base"

    def applies_to(self, criteria: Criteria) -> bool:
        return True

    async def scan(
        self, criteria: Criteria, http: PoliteClient, on_page: PageCallback, area: AreaHints | None = None
    ) -> ScanResult:
        raise NotImplementedError

    async def enrich(self, listing: Listing, http: PoliteClient) -> Listing:
        """Optionally fetch the listing's own page for a fuller description. Default: nothing to add."""
        return listing


def next_page_props(html: str, portal: str) -> dict:
    match = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    try:
        if match:
            return json.loads(match.group(1))["props"]["pageProps"]
    except (ValueError, KeyError, TypeError) as error:
        raise SourceBroken(f"{portal} returned unreadable page data") from error
    raise SourceBroken(f"{portal} page had no embedded data (layout may have changed)")


def slugify(place: str) -> str:
    """'Clapham Common' -> 'clapham-common'."""
    return re.sub(r"[^a-z0-9]+", "-", place.lower()).strip("-")


MAX_AREAS = 5  # how many neighbouring postcode areas to search when a distance limit is set


def area_slugs(criteria: Criteria, area: AreaHints | None) -> list[str]:
    """Area names to try on a portal, best first. An empty list means "search all London".

    A plain place name the renter typed ("Brixton") is tried first. Full street addresses are not
    place names, so for those we go straight to the postcode areas found by the geocoder.
    """
    if criteria.all_london or not criteria.location:
        return []

    slugs: list[str] = []
    typed = slugify(criteria.location)
    looks_like_a_place_name = "," not in criteria.location and not any(c.isdigit() for c in criteria.location)
    if looks_like_a_place_name:
        slugs.append(typed)

    if area:
        if criteria.max_distance_km:
            slugs += [code.lower() for code in area.nearby_outcodes[:MAX_AREAS]]
        elif area.outcode:
            slugs.append(area.outcode.lower())
        for name in (area.ward, area.district):
            if name:
                slugs.append(slugify(name))
    return list(dict.fromkeys(slugs))


def monthly_price(amount: float, period: str) -> int:
    """Convert a rent quoted per week/month/quarter/year into pounds per calendar month."""
    period = period.lower()
    if period.startswith(("pw", "week")):
        return round(amount * WEEKS_PER_MONTH)
    if period.startswith(("pq", "quarter")):
        return round(amount / 3)
    if period.startswith(("pa", "year", "annual")):
        return round(amount / 12)
    return round(amount)


def guess_furnishing(text: str) -> str | None:
    """Portals mostly bury furnishing in free text, so look for the common phrases.

    Returns None when the text is silent or offers both ("furnished or unfurnished").
    """
    lowered = text.lower()
    says_unfurnished = "unfurnished" in lowered
    says_furnished = bool(re.search(r"(?<!un)furnished", lowered))
    if says_unfurnished and says_furnished:
        return None
    if says_unfurnished:
        return "unfurnished"
    if says_furnished:
        return "furnished"
    return None


def iso_days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
