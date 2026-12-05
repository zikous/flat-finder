"""Roomrs: furnished rooms in shared New York apartments, let by Roomrs itself.

Its search page embeds every apartment with a room on offer as JSON (__NEXT_DATA__), all of them on one page,
so it is read once for the whole city. Each room on offer is one listing; an apartment's own page adds the
description, every photo labelled by room, the floorplan and each room's size and furniture.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date

from fetching.client import Broken
from homes.listings import Listing, Photo, Place
from hunt.sources.portal import Page, Portal, ScanFilters, next_data, strip_tags
from places.geometry import Point

BASE = "https://www.roomrs.com"
ANY_RENT = 99_999  # the top of an open-ended price range


def _number(text) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _colour(room: dict, apartment: dict) -> str:
    """Rooms are named by colour after their apartment: "651-4-Blue" is the Blue room of 651-4."""
    return (room.get("slug") or "").removeprefix(f"{apartment.get('slug')}-")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def _photos_of(room: str, rooms: set[str], pictures: list[tuple[str, str]]) -> list[Photo]:
    """The room's own photos first, then the shared spaces. Photos of the other bedrooms are left out."""
    others = {colour.lower() for colour in rooms} - {room.lower()}
    own, shared = [], []
    for label, url in pictures:
        words = _words(label)
        if room.lower() in words:
            own.append(Photo(url=url))
        elif not words & others:
            shared.append(Photo(url=url))
    return own + shared


def _pictures(apartment: dict) -> list[tuple[str, str]]:
    """(label, url) of each apartment photo in the site's order. The label falls back to the file name."""
    found = []
    for component in sorted(apartment.get("apartmentsComponents") or [], key=lambda item: item.get("order") or 0):
        image = component.get("image") or {}
        url = ((image.get("fileRelatedMorphs") or {}).get("file") or {}).get("url")
        if url:
            found.append((f"{image.get('label') or ''} {url.rsplit('/', 1)[-1].replace('_', ' ')}", url))
    return found


def _available(room: dict) -> str | None:
    vacancy = (room.get("next_vacancy_date") or "")[:10]
    if not vacancy:
        return None
    return "now" if room.get("occupancy_status") == "Vacant" or vacancy <= date.today().isoformat() else vacancy


def _names(links: dict | None) -> list[str]:
    return [item["name"] for item in (links or {}).get("amenity") or [] if item.get("name")]


class Roomrs(Portal):
    name = "roomrs"
    label = "Roomrs"
    city = "nyc"
    citywide = True

    def supports(self, filters: ScanFilters) -> bool:
        return filters.rooms

    async def scan(self, filters: ScanFilters, area: str) -> AsyncIterator[Page]:
        url = f"{BASE}/room-rentals"
        if filters.min_rent is not None or filters.max_rent:
            url += f"?priceRange={filters.min_rent or 0},{filters.max_rent or ANY_RENT}"
        try:
            search = next_data(await self.page(url), "Roomrs")["initialState"]["search"]
            apartments = search["apartments"]
        except KeyError as error:
            raise Broken("Roomrs search page had no results data (its layout may have changed)") from error
        found = [listing for apartment in apartments for listing in self._parse(apartment)]
        # Every apartment comes on the one page; the site's "load more" is a private API we do not use.
        yield Page(listings=found, last=len(apartments) >= (search.get("count") or 0))

    def _parse(self, apartment: dict) -> list[Listing]:
        neighbourhood = ((apartment.get("apartmentsNeighborhoodLinks") or {}).get("neighborhood") or {}).get("name")
        borough = apartment.get("borough") or ""
        slug = apartment.get("slug")
        if not slug or not neighbourhood or not borough:
            return []
        page = f"{BASE}/room-rentals/nyc/{_slug(borough)}/{_slug(neighbourhood)}/{slug}"
        building = (apartment.get("buildingsApartmentsLinks") or {}).get("building") or {}
        position = ((building.get("map_data") or {}).get("coordinates")) or {}
        point = Point(lat=position["lat"], lon=position["long"]) if position.get("lat") else None
        bedrooms = _number(apartment.get("bedrooms"))
        bathrooms = _number(apartment.get("bathrooms"))
        sqft = _number(apartment.get("sqft"))
        offers = {
            (offer.get("room") or {}).get("id"): offer
            for offer in apartment.get("limitedOffers") or []
            if offer.get("isActive")
        }
        rooms = [
            room
            for room in (apartment.get("apartmentsRoomsLinks") or {}).get("room") or []
            if room.get("sales_status", "Available") == "Available"
        ]
        colours = {_colour(room, apartment) for room in rooms}
        pictures = _pictures(apartment)

        listings = []
        for room in rooms:
            rent = _number(room.get("ideal_rent")) or _number(room.get("quoted_rent"))
            if not rent or not room.get("id"):
                continue
            colour = _colour(room, apartment)
            features = [f"{bedrooms:g} bedroom apartment" if bedrooms else "", f"{sqft:g} sq ft" if sqft else ""]
            offer = offers.get(room["id"])
            if offer and _number(offer.get("discount")):
                features.append(f"{_number(offer['discount']):g}% off until {offer.get('promotionEnd')}")
            listings.append(
                Listing(
                    portal=self.name,
                    source_id=str(room["id"]),
                    url=f"{page}?room={room.get('slug')}",
                    title=f"{colour} room in a {bedrooms:g} bedroom apartment" if bedrooms else f"{colour} room",
                    address=f"{apartment.get('building_id') or ''}, {neighbourhood}, {borough}".lstrip(", "),
                    rent_pcm=round(rent),
                    bathrooms=round(bathrooms) if bathrooms else None,
                    kind="room",
                    furnishing="furnished",
                    available=_available(room),
                    features=[feature for feature in features if feature],
                    photos=_photos_of(colour, colours, pictures),
                    place=Place(point=point, precision="exact" if point else "unknown", district=borough),
                    is_room=True,
                )
            )
        return listings

    async def open(self, listing: Listing) -> Listing:
        data = next_data(await self.page(listing.url.split("?")[0], detail=True), "Roomrs").get("data") or {}
        apartment = data.get("apartment")
        if not apartment:
            raise Broken("Roomrs listing page had no apartment data (its layout may have changed)")
        rooms = (apartment.get("apartmentsRoomsLinks") or {}).get("room") or []
        room = next((room for room in rooms if str(room.get("id")) == listing.source_id), None)
        listing.description = strip_tags(apartment.get("description") or "") or listing.description
        features = list(listing.features)
        if room:
            colour = _colour(room, apartment)
            listing.available = _available(room) or listing.available
            sqft = _number(room.get("sqft"))
            features += [f"Room: {sqft:g} sq ft" if sqft else "", room.get("bed_type") or ""]
            features += _names(room.get("roomsAmenitiesLinks"))
            photos = _photos_of(colour, {_colour(other, apartment) for other in rooms}, _pictures(apartment))
            listing.photos = photos or listing.photos
            listing.furnishing = "unfurnished" if (room.get("type") or "").lower() == "unfurnished" else "furnished"
        features += _names(apartment.get("apartmentsAmenitiesLinks"))
        things = (apartment.get("apartmentsThingsToKnows") or {}).get("thingsToKnow") or []
        features += [thing["name"] for thing in things if thing.get("name")]
        listing.features = list(dict.fromkeys(feature for feature in features if feature))
        plan = (apartment.get("floorPlan") or {}).get("url")
        if plan and not any(photo.kind == "floorplan" for photo in listing.photos):
            listing.photos.append(Photo(url=plan, kind="floorplan"))
        listing.detailed = True
        return listing
