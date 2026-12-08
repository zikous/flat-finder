"""OnTheMarket lettings. Search and listing pages both embed their data as JSON (Redux state)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from homes.listings import Listing, Photo, Place
from hunt.sources.portal import (
    PAGES_PER_AREA,
    Page,
    Portal,
    ScanFilters,
    days_ago,
    furnishing_in,
    monthly_rent,
    next_data,
    strip_tags,
    uk_date,
)
from places.geometry import Point

BASE = "https://www.onthemarket.com"
FULL_SIZE = "1024x1024"  # search pages give 480x320 thumbnails; every photo also exists in this size


def full_size(url: str) -> str:
    return re.sub(r"-\d+x\d+(\.\w+)$", rf"-{FULL_SIZE}\1", url)


def redux_state(html: str) -> dict:
    return next_data(html, "OnTheMarket")["initialReduxState"]


class OnTheMarket(Portal):
    name = "onthemarket"
    label = "OnTheMarket"

    async def scan(self, filters: ScanFilters, outcode: str) -> AsyncIterator[Page]:
        wanted = {
            "max-price": filters.max_rent,
            "min-price": filters.min_rent,
            "min-bedrooms": filters.min_bedrooms,
            "max-bedrooms": filters.max_bedrooms,
        }
        wanted = {name: value for name, value in wanted.items() if value is not None}
        for number in range(1, PAGES_PER_AREA + 1):
            params = wanted | ({"page": number} if number > 1 else {})
            results = redux_state(await self.page(f"{BASE}/to-rent/property/{outcode.lower()}/", params=params))[
                "results"
            ]
            found = [listing for raw in results.get("list", []) if (listing := self._parse(raw))]
            last = not found or not results.get("paginationControls", {}).get("next")
            yield Page(listings=found, last=last)
            if last:
                return

    def _parse(self, raw: dict) -> Listing | None:
        price_text = raw.get("price") or ""
        monthly = re.search(r"£([\d,]+)\s*pcm", price_text)
        weekly = re.search(r"£([\d,]+)\s*pw", price_text)
        found = monthly or weekly
        if not found:
            return None
        amount = int(found.group(1).replace(",", ""))
        location = raw.get("location") or {}
        added_label = (raw.get("days-since-added-reduced") or "").lower()
        added = days_ago(0) if "today" in added_label else days_ago(1) if "yesterday" in added_label else None
        features = [str(feature) for feature in raw.get("features") or []]
        point = Point(lat=location["lat"], lon=location["lon"]) if location.get("lat") else None
        return Listing(
            portal=self.name,
            source_id=str(raw["id"]),
            url=BASE + raw["details-url"],
            title=raw.get("property-title") or "",
            address=raw.get("address") or "",
            rent_pcm=monthly_rent(amount, "pcm" if monthly else "pw"),
            bedrooms=raw.get("bedrooms"),
            bathrooms=raw.get("bathrooms"),
            kind=(raw.get("humanised-property-type") or "").lower() or None,
            furnishing=furnishing_in(" ".join(features)),
            features=features,
            photos=[
                Photo(url=full_size(image["default"])) for image in raw.get("images") or [] if image.get("default")
            ],
            place=Place(point=point, precision="street" if point else "unknown"),
            added=added,
        )

    async def open(self, listing: Listing) -> Listing:
        data = redux_state(await self.page(listing.url, detail=True))["property"]
        details = (data.get("lettingDetails") or {}).get("items") or []
        details_text = " ".join(details)

        listing.description = strip_tags(data.get("description") or "") or listing.description
        listing.features = list(dict.fromkeys(listing.features + details))
        listing.furnishing = furnishing_in(details_text) or listing.furnishing
        available = re.search(r"Availability date: (\d{1,2} \w+ \d{4})", details_text)
        if "Available now" in details_text or "Availability date: Now" in details_text:
            listing.available = "now"
        elif available:
            listing.available = uk_date(available.group(1)) or listing.available
        photos = [
            Photo(url=f"{image['prefix']}-{FULL_SIZE}.jpg") for image in data.get("images") or [] if image.get("prefix")
        ]
        plans = [
            Photo(url=plan["largeUrl"], kind="floorplan")
            for plan in data.get("floorplans") or []
            if plan.get("largeUrl") and plan.get("isImage")
        ]
        listing.photos = (photos + plans) or listing.photos
        location = data.get("location") or {}
        if location.get("lat"):
            listing.place.point = Point(lat=location["lat"], lon=location["lon"])
            listing.place.precision = "street"
        listing.detailed = True
        return listing
