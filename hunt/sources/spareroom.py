"""SpareRoom: rooms in shared homes. Result cards carry their data in data-listing-* attributes."""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator

from bs4 import BeautifulSoup

from fetching import Blocked
from homes.listings import Listing, Photo, Place
from hunt.sources.portal import (
    PAGES_PER_AREA,
    Page,
    Portal,
    ScanFilters,
    days_ago,
    furnishing_in,
    money,
    monthly_rent,
)
from places.geometry import Point

BASE = "https://www.spareroom.co.uk"
CAPTCHA = "captcha: true"  # in the page's settings when results are held back behind a captcha
GALLERY_PHOTO = re.compile(r"(?:https:)?//photos\d?\.spareroom\.co\.uk/images/flatshare/listings/large/[^\"'\s)>?]+")


def absolute(url: str) -> str:
    return "https:" + url if url.startswith("//") else url


class SpareRoom(Portal):
    name = "spareroom"
    label = "SpareRoom"

    def supports(self, filters: ScanFilters) -> bool:
        return filters.rooms

    async def scan(self, filters: ScanFilters, outcode: str) -> AsyncIterator[Page]:
        offset = 0
        seen: set[str] = set()
        wanted = {"max_rent": filters.max_rent, "min_rent": filters.min_rent, "per": "pcm"}
        wanted = {name: value for name, value in wanted.items() if value is not None}
        for _ in range(PAGES_PER_AREA):
            params = wanted | ({"offset": offset} if offset else {})
            text = await self.page(f"{BASE}/flatshare/{outcode.lower()}", params=params)
            cards = BeautifulSoup(text, "html.parser").select("li.listing-result")
            if not cards and CAPTCHA in text:
                # It sends us to its search form, behind a captcha, instead of the results: say so, never "0 found".
                raise Blocked("SpareRoom asks for a captcha before showing results")
            found = [listing for card in cards if (listing := self._parse(card)) and listing.key not in seen]
            seen.update(listing.key for listing in found)
            last = not found
            yield Page(listings=found, last=last)
            if last:
                return
            offset += len(cards)

    def _parse(self, card) -> Listing | None:
        def attr(name: str) -> str:
            return html.unescape(card.get(f"data-listing-{name}", ""))

        listing_id = card.get("data-listing-id")
        # For several rooms in one home the headline rate is the whole home; the normalised rate is per room.
        rate = money(attr("ad-rate-normalised")) or money(attr("ad-headline-rate"))
        period = attr("ad-rate-normalised-period") or attr("ad-headline-rate-period") or "pcm"
        if not listing_id or not rate:
            return None

        link = card.select_one("a.listing-card__link")
        image = card.select_one("img.listing-card__main-image")
        description = card.select_one(".listing-card__short_description")
        text = description.get_text(" ", strip=True) if description else ""
        postcode = attr("postcode")
        days_old = attr("days-old")
        return Listing(
            portal=self.name,
            source_id=listing_id,
            url=BASE + link["href"].split("?")[0] if link else f"{BASE}/{listing_id}",
            title=attr("title"),
            address=f"{attr('neighbourhood')} ({postcode})".strip(),
            rent_pcm=monthly_rent(rate, period),
            kind="room",
            furnishing=furnishing_in(text),
            available="now" if attr("available-now") == "1" else None,
            description=text,
            features=[attr("advertiser-role")] if attr("advertiser-role") else [],
            photos=[Photo(url=absolute(image["src"].split("?")[0]))] if image and image.get("src") else [],
            place=Place(outcode=postcode or None, precision="outcode" if postcode else "unknown"),
            added=days_ago(int(days_old)) if days_old.isdigit() else None,
            is_room=True,
        )

    async def open(self, listing: Listing) -> Listing:
        page = await self.page(listing.url, detail=True)
        found = dict.fromkeys(absolute(match) for match in GALLERY_PHOTO.findall(page))
        # The page also shows "similar ads", each with a square thumbnail; the gallery's own photos have none.
        thumbnails = set(re.findall(r"listings/square/(\S+?\.jpg)", page))
        photos = [Photo(url=url) for url in found if url.split("/large/")[1] not in thumbnails]
        listing.photos = photos or listing.photos
        soup = BeautifulSoup(page, "html.parser")
        description = soup.select_one("p.detaildesc")
        if description:
            listing.description = description.get_text("\n", strip=True) or listing.description
        details = soup.select_one(".listing__details")
        if details:
            listing.features = list(dict.fromkeys(listing.features + [details.get_text(" ", strip=True)]))
        listing.furnishing = furnishing_in(listing.description) or listing.furnishing
        position = re.search(r'latitude: "([\d.\-]+)",\s*longitude: "([\d.\-]+)"', page)
        if position:
            listing.place.point = Point(lat=float(position.group(1)), lon=float(position.group(2)))
            listing.place.precision = "street"
        listing.detailed = True
        return listing
