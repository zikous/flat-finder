"""SpareRoom rooms and flatshares. Cards carry their data in data-listing-* attributes."""

from __future__ import annotations

import html
import re

from bs4 import BeautifulSoup

from models import AreaHints, Criteria, Listing
from providers.fetch import PoliteClient, SourceBroken

from .base import MAX_PAGES, PageCallback, ScanResult, Source, area_slugs, guess_furnishing, iso_days_ago, monthly_price

BASE = "https://www.spareroom.co.uk"
LISTING_PHOTO = re.compile(r"(?:https:)?//photos\d?\.spareroom\.co\.uk/images/flatshare/listings/large/[^\"'\s)>?]+")


def money(text: str) -> int | None:
    match = re.search(r"([\d,]+)", html.unescape(text or ""))
    return int(match.group(1).replace(",", "")) if match else None


def photo_url(src: str) -> str:
    return "https:" + src if src.startswith("//") else src


class SpareRoom(Source):
    name = "spareroom"

    def applies_to(self, criteria: Criteria) -> bool:
        return criteria.room_search

    def _search_url(self, slug: str | None, offset: int) -> str:
        path = "/flatshare/london" + (f"/{slug}" if slug else "")
        # No rent or sort parameters: SpareRoom's robots.txt rules those out, so we filter ourselves.
        return BASE + path + (f"?offset={offset}" if offset else "")

    async def scan(
        self, criteria: Criteria, http: PoliteClient, on_page: PageCallback, area: AreaHints | None = None
    ) -> ScanResult:
        # SpareRoom knows area names (not postcodes); take the first name it has a page for.
        slug = None
        for candidate in area_slugs(criteria, area):
            try:
                await http.get(self._search_url(candidate, 0))
                slug = candidate
                break
            except SourceBroken:
                continue

        listings: dict[str, Listing] = {}
        complete = False
        offset = 0

        for _ in range(MAX_PAGES):
            response = await http.get(self._search_url(slug, offset))
            cards = BeautifulSoup(response.text, "html.parser").select("li.listing-result")

            new_on_this_page = 0
            for card in cards:
                listing = self._parse(card)
                if listing and listing.key not in listings:
                    listings[listing.key] = listing
                    new_on_this_page += 1
            await on_page(self.name, len(listings))

            if new_on_this_page == 0:
                complete = True
                break
            offset += len(cards)

        note = "" if complete else f"stopped after {MAX_PAGES} pages"
        if slug is None and not criteria.all_london and criteria.location:
            note = (note + "; " if note else "") + "no SpareRoom page for that area, searched all London"
        return ScanResult(list(listings.values()), complete, note)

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
        neighbourhood = attr("neighbourhood")
        postcode = attr("postcode")
        days_old = attr("days-old")
        text = description.get_text(" ", strip=True) if description else ""

        return Listing(
            portal=self.name,
            source_id=listing_id,
            url=BASE + link["href"].split("?")[0] if link else f"{BASE}/{listing_id}",
            title=attr("title"),
            address=f"{neighbourhood} ({postcode})".strip(),
            area=neighbourhood,
            price_pcm=monthly_price(rate, period),
            property_type=attr("property-type") or None,
            furnishing=guess_furnishing(text),
            available="now" if attr("available-now") == "1" else None,
            description=text,
            features=[attr("advertiser-role")] if attr("advertiser-role") else [],
            photos=[photo_url(image["src"].split("?")[0])] if image and image.get("src") else [],
            added=iso_days_ago(int(days_old)) if days_old.isdigit() else None,
            is_room=True,
        )

    async def enrich(self, listing: Listing, http: PoliteClient) -> Listing:
        """The search card shows one photo. The listing page has all of them, in full size."""
        try:
            response = await http.get(listing.url)
        except SourceBroken:
            return listing
        found = dict.fromkeys(photo_url(match) for match in LISTING_PHOTO.findall(response.text))
        # The page also shows "similar ads", each with a square thumbnail; the gallery's photos have none.
        thumbnails = set(re.findall(r"listings/square/(\S+?\.jpg)", response.text))
        photos = [url for url in found if url.split("/large/")[1] not in thumbnails]
        listing.photos = photos or listing.photos
        listing.detailed = True
        return listing
