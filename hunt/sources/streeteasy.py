"""StreetEasy: whole homes to rent in New York, searched one neighbourhood at a time.

Search and listing pages are Next.js app pages: their data is streamed into the page as React "flight" rows
(`self.__next_f.push`), from which the results and the listing are read. Long texts sit in rows of their own,
referred to as "$<id>". Listing pages are read at /building/<building>/<unit>; robots.txt rules out /rental/*.
StreetEasy guards its pages against bots (PerimeterX): when it shows its challenge we say so and stop.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any, Literal

from bs4 import BeautifulSoup

from fetching.client import Blocked, Broken, Gone, Limit
from homes.listings import MIN_SQFT, Listing, Photo, Place
from hunt.sources.portal import (
    DETAIL_PAGE_CACHE_SECONDS,
    PAGES_PER_AREA,
    SEARCH_PAGE_CACHE_SECONDS,
    Page,
    Portal,
    ScanFilters,
)
from places.geometry import Point

BASE = "https://streeteasy.com"
PHOTOS = "https://photos.zillowstatic.com/fp/"
LIMIT = Limit("portal:streeteasy.com", 1, 2.5, 1)  # one request every 2.5 s, one at a time
CHALLENGE = re.compile(r"px-captcha|Press (?:&amp;|&) Hold|captcha\.px-cdn", re.I)
FLIGHT_ROW = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def flight(page: str) -> str:
    """The React flight data a Next.js app page streams into itself, as one text."""
    return "".join(json.loads(row) for row in FLIGHT_ROW.findall(page))


def embedded(data: str, key: str, starting: str = "") -> Any:
    """The JSON value that follows `"key":` (and starts with `starting`) in the flight data, or None."""
    at = data.find(f'"{key}":{starting}')
    if at < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(data, at + len(key) + 3)[0]
    except ValueError:
        return None


def text_row(data: str, value: Any) -> str:
    """A text the flight data keeps in a row of its own ("$3e" -> the row "3e:T<length in bytes>,<text>")."""
    if not isinstance(value, str) or not value.startswith("$"):
        return value or ""
    row = re.search(rf"(?:^|\n){re.escape(value[1:])}:T([0-9a-f]+),", data)
    if not row:
        return ""
    return data[row.end() :].encode()[: int(row.group(1), 16)].decode(errors="ignore").strip()


def criteria(filters: ScanFilters) -> str:
    """StreetEasy's filter path: "price:2000-4000|beds>=1", leaving out what is not set."""
    parts = []
    low, high = filters.min_rent, filters.max_rent
    if low or high:
        parts.append(f"price:{low or ''}-{high or ''}")
    fewest, most = filters.min_bedrooms, filters.max_bedrooms
    if fewest is not None and most is not None:
        parts.append(f"beds:{fewest}-{most}")
    elif fewest is not None:
        parts.append(f"beds>={fewest}")
    elif most is not None:
        parts.append(f"beds<={most}")
    return "|".join(parts)


def photo(key: str, kind: Literal["photo", "floorplan"] = "photo") -> Photo:
    return Photo(url=f"{PHOTOS}{key}-full.webp", kind=kind)


def humanised(code: str) -> str:
    return code.replace("_", " ").capitalize()


def net_effective(rent: float, months_free: float | None) -> str:
    """The rent averaged over the lease once the free months are taken off, as StreetEasy quotes it."""
    months = months_free or 0
    return f"Net effective rent ${rent:,.0f}" + (
        f" ({months:g} month{'s' if months != 1 else ''} free)" if months else ""
    )


def available(day: str | None) -> str | None:
    if not day:
        return None
    return "now" if day[:10] <= date.today().isoformat() else day[:10]


class StreetEasy(Portal):
    name = "streeteasy"
    label = "StreetEasy"
    city = "nyc"

    async def page(self, url: str, detail: bool = False) -> str:
        cache_for = DETAIL_PAGE_CACHE_SECONDS if detail else SEARCH_PAGE_CACHE_SECONDS
        try:
            text = (await self.http.get(url, cache_for=cache_for, limit=LIMIT)).text
        except Blocked as error:
            raise Blocked(f"StreetEasy turned the app away with its bot check ({error})") from error
        if CHALLENGE.search(text[:200_000]) and "self.__next_f" not in text:
            raise Blocked("StreetEasy showed its bot check (Press & Hold) instead of the page")
        return text

    async def scan(self, filters: ScanFilters, neighbourhood: str) -> AsyncIterator[Page]:
        path = f"{BASE}/for-rent/{neighbourhood}"
        if wanted := criteria(filters):
            path += "/" + wanted.replace("|", "%7C").replace(">", "%3E").replace("<", "%3C")
        seen: set[str] = set()
        for number in range(1, PAGES_PER_AREA + 1):
            try:
                text = await self.page(path + (f"?page={number}" if number > 1 else ""))
            except Gone as error:
                raise Broken(f"StreetEasy has no neighbourhood called {neighbourhood!r}") from error
            results = embedded(flight(text), "listingData")
            if not isinstance(results, dict):
                raise Broken("StreetEasy page had no results data (its layout may have changed)")
            edges = results.get("edges") or []
            found = []
            for edge in edges:
                if edge.get("__typename") == "SponsoredRentalEdge":  # an advert, often from another neighbourhood
                    continue
                listing = self._parse(edge.get("node") or {})
                if listing and listing.source_id not in seen:
                    seen.add(listing.source_id)
                    found.append(listing)
            last = not edges or not (results.get("pageInfo") or {}).get("hasNextPage")
            yield Page(listings=found, last=last)
            if last:
                return

    def _parse(self, node: dict) -> Listing | None:
        if not node.get("id") or not node.get("price") or not (node.get("urlPath") or "").startswith("/building/"):
            return None
        beds = node.get("bedroomCount")
        area = node.get("areaName") or ""
        geo = node.get("geoPoint") or {}
        point = Point(lat=geo["latitude"], lon=geo["longitude"]) if geo.get("latitude") else None
        size = node.get("livingAreaSize") or 0
        features = (
            [net_effective(node["netEffectivePrice"], node.get("monthsFree"))] if node.get("netEffectivePrice") else []
        )
        furnished = node.get("furnished")
        return Listing(
            portal=self.name,
            source_id=str(node["id"]),
            url=BASE + node["urlPath"],
            title=("Studio" if beds == 0 else f"{beds} bed" if beds else "Rental") + (f" in {area}" if area else ""),
            address=" ".join(part for part in (node.get("street"), node.get("unit")) if part),
            rent_pcm=round(node["price"]),
            bedrooms=beds,
            bathrooms=node.get("fullBathroomCount") or node.get("halfBathroomCount") or None,
            kind="studio" if beds == 0 else "house" if node.get("buildingType") == "HOUSE" else "apartment",
            furnishing="furnished" if furnished else "unfurnished" if furnished is False else None,
            available=available(node.get("availableAt")),
            size_sqft=size if size >= MIN_SQFT else None,
            features=features,
            photos=[photo(item["key"]) for item in node.get("photos") or [] if item.get("key")],
            place=Place(point=point, precision="street" if point else "unknown"),
        )

    async def open(self, listing: Listing) -> Listing:
        if "/building/" not in listing.url:  # never a /rental/ page: robots.txt rules them out
            return listing
        page = await self.page(listing.url, detail=True)
        data = flight(page)
        unit = embedded(data, "listing", f'{{"id":"{listing.source_id}"')
        if not isinstance(unit, dict):
            raise Broken("StreetEasy listing page had no listing data (its layout may have changed)")

        description = text_row(data, unit.get("description")) or self._described(page)
        listing.description = description or listing.description
        details = unit.get("propertyDetails") or {}
        size = details.get("livingAreaSize") or 0
        listing.size_sqft = size if size >= MIN_SQFT else listing.size_sqft
        listing.available = available(unit.get("availableAt")) or listing.available
        listing.added = unit.get("onMarketAt") or listing.added
        media = unit.get("media") or {}
        photos = [photo(item["key"]) for item in media.get("photos") or [] if item.get("key")]
        plans = [photo(item["key"], "floorplan") for item in media.get("floorPlans") or [] if item.get("key")]
        listing.photos = (photos or listing.photos) + plans
        listing.features = list(dict.fromkeys(listing.features + self._features(details, unit.get("pricing") or {})))
        listing.detailed = True
        return listing

    @staticmethod
    def _described(page: str) -> str:
        """The description as the page's JSON-LD gives it (without its paragraphs)."""
        for script in BeautifulSoup(page, "html.parser").select('script[type="application/ld+json"]'):
            try:
                graph = json.loads(script.string or "").get("@graph") or []
            except ValueError:
                continue
            for item in graph:
                about = item.get("about") or {} if isinstance(item, dict) else {}
                if about.get("description"):
                    return about["description"]
        return ""

    @staticmethod
    def _features(details: dict, pricing: dict) -> list[str]:
        features = []
        fees = (pricing.get("moveInFees") or []) + (pricing.get("monthlyFees") or [])
        if fees and not any("BROKER" in (fee.get("type") or "") for fee in fees):
            features.append("No broker fee")
        for fee in fees:
            amount = (fee.get("calculation") or {}).get("feeQuantifier")
            flat = (fee.get("calculation") or {}).get("calculationType") == "FLAT_FEE"
            if fee.get("typeLabel"):
                features.append(fee["typeLabel"] + (f" ${amount:,.0f}" if flat and amount else ""))
        if pricing.get("netEffectiveRent"):
            features.append(net_effective(pricing["netEffectiveRent"], pricing.get("monthsFree")))
        for group in (details.get("amenities") or {}, details.get("features") or {}):
            for key, values in group.items():
                if isinstance(values, list):
                    features += [humanised(value) + (" view" if key == "views" else "") for value in values]
        return features
