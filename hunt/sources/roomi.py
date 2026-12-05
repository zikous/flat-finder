"""Roomi: rooms in shared homes, mostly in New York. Its pages embed their listings as JSON in the React Server
Components stream (the `self.__next_f.push` chunks).

Only the first page of each search is in the page itself (later pages come from its private API, which we leave
alone), so a scan is never complete and a listing missing from it is not taken to have gone. The search cannot be
narrowed to New York (its location filter matches one exact place name), so points outside the city are dropped.

Posters' names, profiles and ids come with the listings and are never kept; phone numbers and emails are cut out of
descriptions, where scams like to put them.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

from fetching.client import Broken, Gone
from homes.listings import Listing, Photo, Place
from hunt.sources.portal import Page, Portal, ScanFilters, furnishing_in
from places.cities import CITIES
from places.geometry import Point

BASE = "https://roomiapp.com"
NYC = CITIES["nyc"]
ROOM_TYPES = ("private", "shared")  # searched one after the other; "entire" homes are left to the home portals
FLIGHT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
EMAIL = re.compile(r"[\w.+-]+\s*(?:@|\(at\)|\[at\])\s*[\w-]+(?:(?:\.|\s*[(\[]dot[)\]]\s*)[\w-]+)+", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+?1[\s.\-]*)?\(?\d{3}\)?[\s.\-]*\d{3}[\s.\-]*\d{4}(?!\w)")
AMENITY_CODE = re.compile(r"amenity-\d+$")  # unnamed amenities, shown by the site as icons


def flight(page: str) -> str:
    """The React Server Components stream a Next.js app page embeds, as one text."""
    try:
        return "".join(json.loads(chunk) for chunk in FLIGHT_CHUNK.findall(page))
    except ValueError as error:
        raise Broken("Roomi returned unreadable page data") from error


def embedded(stream: str, marker: str) -> Any:
    """The JSON value that follows `marker` in the stream (e.g. '"listing":')."""
    at = stream.find(marker)
    if at < 0:
        raise Broken("Roomi page had no embedded listings (its layout may have changed)")
    try:
        return json.JSONDecoder().raw_decode(stream, at + len(marker))[0]
    except ValueError as error:
        raise Broken("Roomi returned unreadable page data") from error


def scrubbed(text: str) -> str:
    """The text without phone numbers or email addresses."""
    for pattern in (EMAIL, PHONE):
        text = pattern.sub("[removed]", text)
    return text.strip()


class Roomi(Portal):
    name = "roomi"
    label = "Roomi"
    city = "nyc"
    citywide = True

    def supports(self, filters: ScanFilters) -> bool:
        return filters.rooms

    async def scan(self, filters: ScanFilters, area: str) -> AsyncIterator[Page]:
        more = False
        for number, room_type in enumerate(ROOM_TYPES, 1):
            params = {"room_type": room_type, "min_price": filters.min_rent, "max_price": filters.max_rent or None}
            query = "&".join(f"{key}={value}" for key, value in params.items() if value is not None)
            stream = flight(await self.page(f"{BASE}/browse-rooms?{query}"))
            results = embedded(stream, '"pages":[')
            more = more or bool(results.get("hasMore"))
            found = [listing for raw in results.get("data", []) if (listing := self._parse(raw))]
            # Never "last" while the site holds more than its first page: a scan that stops there is not complete.
            yield Page(listings=found, last=number == len(ROOM_TYPES) and not more)

    def _parse(self, raw: Any) -> Listing | None:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("price_per_month"):
            return None
        if raw.get("status", "active") != "active" or raw.get("archived_at") or raw.get("date_deactivated"):
            return None
        point = None
        if raw.get("latitude") is not None and raw.get("longitude") is not None:
            point = Point(lat=float(raw["latitude"]), lon=float(raw["longitude"]))
        if point is None or not NYC.contains(point):
            return None

        room_type = raw.get("room_type") or ""
        is_room = room_type != "entire"
        home = raw.get("property_type") or "home"
        bedrooms = raw.get("bedrooms")
        neighbourhood = raw.get("display_location") or ""
        kind = "room" if is_room else ("studio" if bedrooms == 0 else home)
        title = (
            f"{room_type.capitalize()} room in {'an' if home[0] in 'aeiou' else 'a'} {home}"
            if is_room
            else kind.capitalize()
        )
        amenities = [
            name.removeprefix("amenity-").replace("-", " ")
            for name in raw.get("amenities") or []
            if isinstance(name, str) and not AMENITY_CODE.match(name)
        ]
        features = amenities + [
            fact
            for fact in (
                f"{bedrooms}-bedroom {home}" if is_room and bedrooms else "",
                f"{raw['roommate_count']} roommates" if raw.get("roommate_count") else "",
                f"Deposit ${raw['security_deposit']:,}" if raw.get("security_deposit") else "",
                f"Lease: {raw['lease_duration']}" if raw.get("lease_duration") else "",
            )
            if fact
        ]
        description = scrubbed(raw.get("description") or "")
        available = raw.get("availability_date")
        if available and available <= date.today().isoformat():
            available = "now"
        return Listing(
            portal=self.name,
            source_id=raw["id"],
            url=f"{BASE}/room-rental/{raw.get('slug') or raw['id']}",
            title=f"{title} in {neighbourhood}" if neighbourhood else title,
            address=neighbourhood,
            rent_pcm=round(raw["price_per_month"]),
            bedrooms=None if is_room else bedrooms,
            bathrooms=raw.get("bathrooms"),
            kind=kind,
            furnishing="furnished" if "furnished" in amenities else furnishing_in(description),
            available=available,
            description=description,
            features=features,
            photos=[Photo(url=url) for url in dict.fromkeys(raw.get("photos") or []) if isinstance(url, str)],
            place=Place(point=point, precision="street"),
            added=raw.get("published_at") or raw.get("created_at"),
            is_room=is_room,
        )

    async def open(self, listing: Listing) -> Listing:
        """Its own page carries the same listing, freshly read, and a word on the neighbourhood."""
        stream = flight(await self.page(listing.url, detail=True))
        raw = embedded(stream, '"listing":')
        if not isinstance(raw, dict) or raw.get("id") != listing.source_id:
            raise Broken("Roomi listing page did not hold its listing")
        fresh = self._parse(raw)
        if fresh is None:
            raise Gone("Roomi listing is no longer active")
        about = [
            scrubbed(place["description"])
            for place in raw.get("neighborhoods") or []
            if isinstance(place, dict) and place.get("description")
        ]
        fresh.features += [f"Neighbourhood: {text}" for text in about if text]
        fresh.detailed = True
        return fresh
