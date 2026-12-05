"""Ohana: furnished New York sublets, whole homes and private rooms, mostly for a month or more.

Its city directory lists every New York listing as a link with its title and monthly price, cheapest first,
about 1,500 to a page. It says nothing of where a home is or how big, so a hunt picks a few listings within
budget from it and reads their own pages, whose schema.org data has the rest. Ohana rate-limits quickly, so
it is read slowly and only so many listing pages are read per hunt.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime

from bs4 import BeautifulSoup

from fetching.client import Broken, Gone, Limit
from homes.listings import Listing, Photo, Place
from hunt.sources.portal import (
    DETAIL_PAGE_CACHE_SECONDS,
    SEARCH_PAGE_CACHE_SECONDS,
    Page,
    Portal,
    ScanFilters,
    furnishing_in,
    money,
)
from places.geometry import Point

BASE = "https://liveohana.ai"
DIRECTORY = f"{BASE}/directory/listings/new-york-city"
LIMIT = Limit("portal:liveohana.ai", 1, 4, 1)  # it answers 429 after a few quick requests
DIRECTORY_PAGES = 6
LISTINGS_PER_PAGE = 10
LISTINGS_PER_HUNT = 30
CARD = re.compile(r'href="/listing/([^"]+)">([^<]*)</a><span[^>]*>\s*·\s*(?:<!-- -->)?([^<]*)</span>')
ROOM_TITLE = re.compile(r"(?<!living )(?<!dining )\broom\b|\bbedroom\s+\d|\b(?:private|shared) bedroom\b", re.I)
BEDS_TITLE = re.compile(r"\b(\d)\s*-?\s*(?:br|bd|bed|bedroom)s?\b", re.I)
POSITION = re.compile(r'\\?"lat\\?":(-?[\d.]+),\\?"lng\\?":(-?[\d.]+)')
MINIMUM_STAY = re.compile(r"stays of at least")


class Ohana(Portal):
    name = "ohana"
    label = "Ohana"
    city = "nyc"
    citywide = True

    def supports(self, filters: ScanFilters) -> bool:
        return filters.homes or filters.rooms

    async def page(self, url: str, detail: bool = False) -> str:
        cache_for = DETAIL_PAGE_CACHE_SECONDS if detail else SEARCH_PAGE_CACHE_SECONDS
        return (await self.http.get(url, cache_for=cache_for, limit=LIMIT)).text

    async def scan(self, filters: ScanFilters, area: str) -> AsyncIterator[Page]:
        candidates = await self._candidates(filters)
        chosen = _spread(candidates, LISTINGS_PER_HUNT)
        for start in range(0, len(chosen), LISTINGS_PER_PAGE):
            found = []
            for slug in chosen[start : start + LISTINGS_PER_PAGE]:
                try:
                    listing = await self.open(_stub(slug))
                except Gone:
                    continue  # taken down since the directory was read
                if (filters.rooms if listing.is_room else filters.homes) and listing.rent_pcm:
                    found.append(listing)
            # Only a hunt that read every candidate has seen all of Ohana: otherwise unseen homes are not gone.
            last = start + LISTINGS_PER_PAGE >= len(chosen) and len(chosen) == len(candidates)
            yield Page(listings=found, last=last)
        if not chosen:
            yield Page(listings=[], last=True)

    async def _candidates(self, filters: ScanFilters) -> list[str]:
        """Slugs of the directory's listings that could suit, judged by their title and price alone."""
        slugs: list[str] = []
        for number in range(1, DIRECTORY_PAGES + 1):
            text = await self.page(DIRECTORY + (f"?page={number}" if number > 1 else ""))
            cards = CARD.findall(text)
            if not cards:
                raise Broken("Ohana's directory had no listings (its layout may have changed)")
            for slug, title, price in cards:
                rent = money(price) if price.startswith("$") else None
                if rent and _could_suit(slug, html.unescape(title), rent, filters):
                    slugs.append(slug)
            dearest = max(money(price) or 0 for _, _, price in cards)
            if filters.max_rent and dearest > filters.max_rent or f"?page={number + 1}" not in text:
                break
        return list(dict.fromkeys(slugs))

    async def open(self, listing: Listing) -> Listing:
        page = await self.page(listing.url, detail=True)
        offer = _offer(page)
        home = offer.get("itemOffered") or {}
        soup = BeautifulSoup(page, "html.parser")
        # The lease, furnishing and kind of home, each a heading and a line; never the host's name.
        headings = soup.select('div[class="min-w-0"] > h2.font-sans.text-lg')
        rows = [text for heading in headings if not (text := heading.get_text(strip=True)).startswith("Hosted by")]
        is_room = home.get("@type") == "Room" or home.get("additionalType") == "PrivateRoom"
        beds = home.get("numberOfBedrooms")
        where = home.get("containedInPlace") or {}
        address = home.get("address") or {}
        stay = soup.find(string=MINIMUM_STAY)
        ends = offer.get("availabilityEnds")
        features = [*rows, *([stay.strip()] if stay else [])]
        if ends:
            features.append(f"Available until {ends}")
        if is_room and beds:
            features.append(f"Room in a {beds}-bedroom home")

        listing.title = html.unescape(home.get("name") or listing.title)
        listing.address = ", ".join(
            part for part in (where.get("name"), address.get("addressLocality"), address.get("addressRegion")) if part
        )
        listing.rent_pcm = round(offer["price"]) if offer.get("price") else listing.rent_pcm
        listing.bedrooms = None if is_room else beds
        listing.bathrooms = home.get("numberOfBathroomsTotal")
        listing.is_room = is_room
        listing.kind = "room" if is_room else ("studio" if beds == 0 else (home.get("@type") or "").lower() or None)
        listing.furnishing = furnishing_in(" ".join(rows)) or ("furnished" if "Move-in ready" in rows else None)
        listing.available = _available(offer.get("availabilityStarts"))
        listing.description = home.get("description") or listing.description
        listing.features = list(dict.fromkeys(features))
        listing.photos = [Photo(url=url) for url in home.get("image") or []] or listing.photos
        position = POSITION.search(page)
        if position:
            point = Point(lat=float(position.group(1)), lon=float(position.group(2)))
            listing.place = Place(point=point, precision="street", district=where.get("name"))
        listing.detailed = True
        return listing


def _stub(slug: str) -> Listing:
    return Listing(portal="ohana", source_id=slug, url=f"{BASE}/listing/{slug}")


def _could_suit(slug: str, title: str, rent: float, filters: ScanFilters) -> bool:
    if filters.max_rent and rent > filters.max_rent or filters.min_rent and rent < filters.min_rent:
        return False
    room = bool(ROOM_TITLE.search(f"{title} {slug.replace('-', ' ')}"))  # slugs often say more than titles
    if not (filters.rooms if room else filters.homes):
        return False
    beds = BEDS_TITLE.search(title)
    if room or not beds:
        return True
    count = 0 if "studio" in title.lower() else int(beds.group(1))
    return (filters.min_bedrooms or 0) <= count <= (filters.max_bedrooms if filters.max_bedrooms is not None else 99)


def _spread(slugs: list[str], count: int) -> list[str]:
    """`count` slugs spread evenly over the list (sorted by price), starting somewhere new each day."""
    if len(slugs) <= count:
        return slugs
    step = len(slugs) / count
    shift = date.today().toordinal() % max(1, int(step))
    return [slugs[int(index * step) + shift] for index in range(count)]


def _offer(page: str) -> dict:
    for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Offer":
            return data
    raise Broken("Ohana listing page had no offer data (its layout may have changed)")


def _available(start: str | None) -> str | None:
    if not start:
        return None
    try:
        day = datetime.strptime(start[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return "now" if day <= date.today() else day.isoformat()
