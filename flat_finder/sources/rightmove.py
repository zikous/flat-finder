"""Rightmove lettings.

Rightmove's search pages embed their results as JSON in a __NEXT_DATA__ script tag, so we read that
rather than scraping the HTML.
"""
from __future__ import annotations

import json
import re

from .. import config
from ..models import AreaHints, Criteria, Listing
from .base import KM_PER_MILE, PageCallback, ScanResult, Source, area_slugs, guess_furnishing, monthly_price
from .http import PoliteClient, SourceBroken

BASE = "https://www.rightmove.co.uk"
LONDON_REGION = "REGION^93917"
PAGE_SIZE = 24
# Radii (in miles) Rightmove accepts.
RADIUS_OPTIONS = [0.25, 0.5, 1, 3, 5, 10, 15, 20, 30, 40]


def next_data(html: str) -> dict:
    match = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    if not match:
        raise SourceBroken("Rightmove page had no embedded data (layout may have changed)")
    return json.loads(match.group(1))


def landing_page_name(slug: str) -> str:
    """'sw1e' -> 'SW1E', 'st-james-s' -> 'St-James-S', 'brixton' -> 'Brixton'."""
    is_postcode_area = "-" not in slug and any(char.isdigit() for char in slug)
    if is_postcode_area:
        return slug.upper()
    return "-".join(word.capitalize() for word in slug.split("-"))


class Rightmove(Source):
    name = "rightmove"

    async def _find_location_id(self, criteria: Criteria, area: AreaHints | None, http: PoliteClient) -> tuple[str, str]:
        """Return (locationIdentifier, note). Tries each candidate area name, then falls back to all London."""
        slugs = area_slugs(criteria, area)
        if not slugs:
            return LONDON_REGION, ""

        for slug in slugs:
            try:
                response = await http.get(f"{BASE}/property-to-rent/{landing_page_name(slug)}.html")
                data = next_data(response.text)
                return data["props"]["pageProps"]["searchResults"]["searchParameters"]["locationIdentifier"], ""
            except SourceBroken:
                continue  # no page for that name; try the next one
        return LONDON_REGION, f"Rightmove has no page for '{criteria.location}', searched all London instead"

    def _build_url(self, criteria: Criteria, location_id: str, index: int) -> str:
        params = {
            "locationIdentifier": location_id,
            "maxPrice": criteria.max_rent,
            "sortType": 6,  # newest first
            "index": index,
            "includeLetAgreed": "false",
        }
        if criteria.min_rent:
            params["minPrice"] = criteria.min_rent
        if criteria.min_bedrooms is not None:
            params["minBedrooms"] = criteria.min_bedrooms
        if criteria.max_bedrooms is not None:
            params["maxBedrooms"] = criteria.max_bedrooms
        if criteria.furnishing != "either":
            params["furnishTypes"] = criteria.furnishing
        if criteria.property_type == "house":
            params["propertyTypes"] = "detached,semi-detached,terraced"
        elif criteria.property_type in ("flat", "studio"):
            params["propertyTypes"] = "flat"
        if not criteria.room_search:
            params["dontShow"] = "houseShare,retirement,student"
        if criteria.max_distance_km and not criteria.all_london:
            miles = criteria.max_distance_km / KM_PER_MILE
            params["radius"] = next((r for r in RADIUS_OPTIONS if r >= miles), RADIUS_OPTIONS[-1])

        query = "&".join(f"{key}={str(value).replace('^', '%5E')}" for key, value in params.items())
        return f"{BASE}/property-to-rent/find.html?{query}"

    async def scan(self, criteria: Criteria, http: PoliteClient, on_page: PageCallback,
                   area: AreaHints | None = None) -> ScanResult:
        location_id, note = await self._find_location_id(criteria, area, http)
        listings: dict[str, Listing] = {}
        complete = False

        for page in range(config.MAX_PAGES):
            response = await http.get(self._build_url(criteria, location_id, page * PAGE_SIZE))
            results = next_data(response.text)["props"]["pageProps"]["searchResults"]
            properties = results.get("properties", [])

            for raw in properties:
                listing = self._parse(raw)
                if listing:
                    listings[listing.key] = listing
            await on_page(self.name, len(listings))

            total_pages = len(results.get("pagination", {}).get("options", [])) or 1
            if not properties or page + 1 >= total_pages:
                complete = True
                break

        if not complete:
            note = (note + "; " if note else "") + f"stopped after {config.MAX_PAGES} pages"
        return ScanResult(list(listings.values()), complete, note)

    def _parse(self, raw: dict) -> Listing | None:
        price = raw.get("price") or {}
        if not price.get("amount"):
            return None

        features = [item["description"] for item in raw.get("keyFeatures") or []]
        summary = raw.get("summary") or ""
        location = raw.get("location") or {}
        photos = [
            image["srcUrl"].replace(":443", "")
            for image in (raw.get("images") or [])[:6]
            if image.get("srcUrl")
        ]
        sub_type = raw.get("propertySubType") or ""
        full_text = " ".join([summary, *features])
        address = raw.get("displayAddress") or ""

        return Listing(
            portal=self.name,
            source_id=str(raw["id"]),
            url=f"{BASE}/properties/{raw['id']}",
            title=raw.get("propertyTypeFullDescription") or sub_type,
            address=address,
            area=address.split(",")[-2].strip() if address.count(",") >= 2 else address,
            price_pcm=monthly_price(price["amount"], price.get("frequency", "monthly")),
            bedrooms=raw.get("bedrooms"),
            property_type="studio" if "studio" in full_text.lower()[:200] else sub_type.lower() or None,
            furnishing=guess_furnishing(full_text),
            available=(raw.get("letAvailableDate") or "")[:10] or None,
            description=summary,
            features=features,
            photos=photos,
            lat=location.get("latitude"),
            lon=location.get("longitude"),
            added=raw.get("firstVisibleDate"),
        )
