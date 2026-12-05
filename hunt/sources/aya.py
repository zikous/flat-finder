"""Aya: furnished rooms in its own shared apartments in New York. Its pages embed their data as window.APP_STATE.

A search page shows only its first twelve rooms; the rest come from Aya's private API, which we leave alone.
Aya's server ignores the neighbourhood in the address and renders the same first page for every one, so it is
read once, citywide. With most rooms out of reach, the search is never read to its end, and a room missing from
it is not taken for gone.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import date, datetime

from fetching.client import Broken
from homes.listings import Listing, Photo, Place
from hunt.sources.portal import Page, Portal, ScanFilters, furnishing_in
from places.geometry import Point

BASE = "https://search.helloaya.com"
PHOTOS = "https://helloaya.s3.amazonaws.com/Listing-Images/"
FLOORPLANS = "https://helloaya.s3.amazonaws.com/Floor-Plan/"


def app_state(page: str) -> dict:
    """The state Aya's server renders into the page."""
    start = page.find("window.APP_STATE=")
    if start < 0:
        raise Broken("Aya page had no embedded data (its layout may have changed)")
    try:
        state, _ = json.JSONDecoder().raw_decode(page, start + len("window.APP_STATE="))
        return state
    except ValueError as error:
        raise Broken("Aya returned unreadable page data") from error


def resolved(cache: dict, value, path: tuple[str, ...] = ()):
    """An Apollo cache entry with every reference to another entry followed (but never back round a loop)."""
    if isinstance(value, dict):
        if value.get("type") == "id" and "id" in value:
            ref = value["id"]
            return {} if ref in path else resolved(cache, cache.get(ref, {}), (*path, ref))
        return {key: resolved(cache, item, path) for key, item in value.items()}
    if isinstance(value, list):
        return [resolved(cache, item, path) for item in value]
    return value


def available(text: str | None) -> str | None:
    """'Tue Dec 01 2026 15:00:00 GMT+0000 (...)' -> '2026-12-01', or "now" once that day has come."""
    try:
        day = datetime.strptime((text or "")[:15], "%a %b %d %Y").date()
    except ValueError:
        return None
    return "now" if day <= date.today() else day.isoformat()


class Aya(Portal):
    name = "aya"
    label = "Aya"
    city = "nyc"
    citywide = True

    def supports(self, filters: ScanFilters) -> bool:
        return filters.rooms

    async def scan(self, filters: ScanFilters, area: str) -> AsyncIterator[Page]:
        search = app_state(await self.page(f"{BASE}/rooms-for-rent-nyc")).get("search") or {}
        rooms = search.get("data") or []
        found = [listing for room in rooms if (listing := self._parse(room))]
        # Complete only when every Aya room fits on this one page; otherwise a room missing here may just be unread.
        yield Page(listings=found, last=int(search.get("count") or 0) <= len(rooms))

    def _parse(self, room: dict) -> Listing | None:
        prices = room.get("listingData") or {}
        rent = prices.get("basePrice")
        if not room.get("id") or not rent:
            return None
        neighbourhood = (room.get("neighbourhoodData") or {}).get("location") or ""
        borough = (room.get("neighbourhoodData") or {}).get("city") or ""
        street = (room.get("title") or "").split("#")[0].strip()
        point = Point(lat=room["lat"], lon=room["lng"]) if room.get("lat") and room.get("lng") else None
        return Listing(
            portal=self.name,
            source_id=str(room["id"]),
            url=f"{BASE}/rooms/{room['id']}",
            title=f"Room on {street}" if street else room.get("title", ""),
            address=", ".join(part for part in (street, neighbourhood, borough) if part),
            rent_pcm=round(rent),
            kind="room",
            available=available(prices.get("availableDate")),
            photos=[Photo(url=PHOTOS + photo["name"]) for photo in room.get("listPhotos") or [] if photo.get("name")],
            place=Place(point=point, precision="street" if point else "unknown", district=borough or None),
            is_room=True,
        )

    async def open(self, listing: Listing) -> Listing:
        state = app_state(await self.page(listing.url, detail=True))
        cache = (state.get("apollo") or {}).get("data") or {}
        room = resolved(cache, cache.get(f"ShowListing:{listing.source_id}") or {})
        if not room:
            raise Broken("Aya listing page had no listing data (its layout may have changed)")
        listing.description = (
            "\n\n".join(
                text.strip()
                for text in (room.get("description"), room.get("descriptionOne"), room.get("descriptionTwo"))
                if text and text.strip()
            )
            or listing.description
        )
        photos = [Photo(url=PHOTOS + photo["name"]) for photo in room.get("listPhotos") or [] if photo.get("name")]
        plans = [
            Photo(url=FLOORPLANS + plan["name"], kind="floorplan")
            for plan in room.get("floorPlanPhotos") or []
            if isinstance(plan, dict) and plan.get("name")
        ]
        listing.photos = photos + plans or listing.photos
        prices = room.get("listingData") or {}
        listing.rent_pcm = round(prices["basePrice"]) if prices.get("basePrice") else listing.rent_pcm
        listing.available = available(prices.get("availableDate")) or listing.available
        listing.furnishing = furnishing_in(listing.description) or "furnished"  # every Aya room comes furnished
        home = []
        if str(room.get("bedrooms") or "").isdigit():
            home.append(f"{room['bedrooms']}-bedroom shared apartment")
        if room.get("bathrooms"):
            home.append(f"{room['bathrooms']} bathroom{'s' if room['bathrooms'] != 1 else ''}")
        beds = [
            f"{(bed.get('listsettings') or {}).get('itemName')} bed"
            for bed in room.get("listBedTypes") or []
            if (bed.get("listsettings") or {}).get("itemName")
        ]
        settings = [
            (item.get("listsettings") or {}).get("itemName")
            for group in ("userAmenities", "userSafetyAmenities", "houseRules")
            for item in room.get(group) or []
        ]
        features = [", ".join(home)] if home else []
        listing.features = list(dict.fromkeys(features + beds + [name for name in settings if name]))
        if room.get("street"):
            borough = listing.place.district or ""
            neighbourhood = (room.get("neighbourhoodData") or {}).get("location") or ""
            parts = (room["street"], neighbourhood, borough, f"NY {room.get('zipcode') or ''}".strip())
            listing.address = ", ".join(part for part in parts if part)
        if room.get("lat") and room.get("lng"):
            listing.place.point = Point(lat=room["lat"], lon=room["lng"])
            listing.place.precision = "street"
        listing.place.postcode = room.get("zipcode") or listing.place.postcode
        listing.detailed = True
        return listing
