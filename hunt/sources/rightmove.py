"""Rightmove lettings.

Search pages embed their results as JSON (__NEXT_DATA__). A listing's own page embeds its data in
`window.__PAGE_MODEL`, flattened into an array where values point at other entries by index.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

from homes.listings import MIN_SQFT, Listing, Photo, Place
from hunt.sources.portal import (
    PAGES_PER_AREA,
    Page,
    Portal,
    ScanFilters,
    furnishing_in,
    monthly_rent,
    next_data,
    strip_tags,
    uk_date,
)
from places.geometry import Point
from shared.http_client import Broken

BASE = "https://www.rightmove.co.uk"
MEDIA = "https://media.rightmove.co.uk/"
PAGE_SIZE = 24


class Rightmove(Portal):
    name = "rightmove"
    label = "Rightmove"

    async def _location_id(self, outcode: str) -> str:
        """Rightmove's own id for a postcode district, read from its landing page."""
        html = await self.page(f"{BASE}/property-to-rent/{outcode.upper()}.html", detail=True)
        return next_data(html, "Rightmove")["searchResults"]["searchParameters"]["locationIdentifier"]

    async def scan(self, filters: ScanFilters, outcode: str) -> AsyncIterator[Page]:
        location = await self._location_id(outcode)
        for number in range(PAGES_PER_AREA):
            params = {
                "locationIdentifier": location,
                "sortType": 6,  # newest first
                "index": number * PAGE_SIZE,
                "includeLetAgreed": "false",
                "dontShow": "houseShare,retirement,student",
            }
            for name, value in (
                ("maxPrice", filters.max_rent),
                ("minPrice", filters.min_rent),
                ("minBedrooms", filters.min_bedrooms),
                ("maxBedrooms", filters.max_bedrooms),
            ):
                if value is not None:
                    params[name] = value
            query = "&".join(f"{key}={str(value).replace('^', '%5E')}" for key, value in params.items())
            results = next_data(await self.page(f"{BASE}/property-to-rent/find.html?{query}"), "Rightmove")
            results = results["searchResults"]
            found = [listing for raw in results.get("properties", []) if (listing := self._parse(raw))]
            pages = len(results.get("pagination", {}).get("options", [])) or 1
            last = not found or number + 1 >= pages
            yield Page(listings=found, last=last)
            if last:
                return

    def _parse(self, raw: dict) -> Listing | None:
        price = raw.get("price") or {}
        if not price.get("amount"):
            return None
        features = [item["description"] for item in raw.get("keyFeatures") or []]
        summary = raw.get("summary") or ""
        location = raw.get("location") or {}
        sub_type = (raw.get("propertySubType") or "").lower()
        point = None
        if location.get("latitude"):
            point = Point(lat=location["latitude"], lon=location["longitude"])
        return Listing(
            portal=self.name,
            source_id=str(raw["id"]),
            url=f"{BASE}/properties/{raw['id']}",
            title=raw.get("propertyTypeFullDescription") or sub_type,
            address=raw.get("displayAddress") or "",
            rent_pcm=monthly_rent(price["amount"], price.get("frequency", "monthly")),
            bedrooms=raw.get("bedrooms"),
            bathrooms=raw.get("bathrooms"),
            kind="studio" if "studio" in summary.lower()[:200] else sub_type or None,
            furnishing=furnishing_in(" ".join([summary, *features])),
            available=(raw.get("letAvailableDate") or "")[:10] or None,
            description=summary,
            features=features,
            photos=[Photo(url=MEDIA + image["url"]) for image in raw.get("images") or [] if image.get("url")],
            place=Place(point=point, precision="street" if point else "unknown"),
            added=raw.get("firstVisibleDate"),
        )

    async def open(self, listing: Listing) -> Listing:
        html = await self.page(listing.url, detail=True)
        data = _page_model(html)
        text = data.get("text") or {}
        lettings = data.get("lettings") or {}

        listing.description = _plain(text.get("description") or "") or listing.description
        listing.features = list(dict.fromkeys(listing.features + (data.get("keyFeatures") or [])))
        photos = [Photo(url=image["url"]) for image in data.get("images") or [] if image.get("url")]
        plans = [Photo(url=plan["url"], kind="floorplan") for plan in data.get("floorplans") or [] if plan.get("url")]
        listing.photos = (photos + plans) or listing.photos
        sqft = next((size for size in data.get("sizings") or [] if size.get("unit") == "sqft"), None)
        if sqft and int(sqft["maximumSize"]) >= MIN_SQFT:  # agents sometimes type 1 for "unknown"
            listing.size_sqft = int(sqft["maximumSize"])
        furnish = (lettings.get("furnishType") or "").lower()
        listing.furnishing = furnishing_in(furnish) or listing.furnishing
        available = lettings.get("letAvailableDate") or ""
        listing.available = "now" if available.lower() == "now" else uk_date(available) or listing.available
        location = data.get("location") or {}
        if location.get("latitude"):
            exact = location.get("pinType") == "ACCURATE_POINT"
            listing.place.point = Point(lat=location["latitude"], lon=location["longitude"])
            listing.place.precision = "exact" if exact else "street"
        listing.detailed = True
        return listing


def _page_model(html: str) -> dict:
    start = html.find("__PAGE_MODEL")
    if start < 0:
        raise Broken("Rightmove listing page had no embedded data (its layout may have changed)")
    try:
        model, _ = json.JSONDecoder().raw_decode(html[html.index("{", start) :])
        table = json.loads(model["data"])
    except (ValueError, KeyError) as error:
        raise Broken("Rightmove returned unreadable listing data") from error

    def unflatten(index: int) -> Any:
        value = table[index]
        if isinstance(value, dict):
            return {key: unflatten(item) for key, item in value.items()}
        if isinstance(value, list):
            return [unflatten(item) for item in value]
        return value

    return unflatten(0).get("propertyData") or {}


def _plain(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", strip_tags(text))
