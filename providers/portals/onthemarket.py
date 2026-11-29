"""OnTheMarket lettings. Like Rightmove, the pages embed their data as JSON."""

from __future__ import annotations

import html
import re

from models import AreaHints, Listing
from providers.fetch import PoliteClient, SourceBroken

from .base import (
    MAX_PAGES,
    PageCallback,
    ScanResult,
    Source,
    area_slugs,
    guess_furnishing,
    iso_days_ago,
    monthly_price,
    next_page_props,
)

BASE = "https://www.onthemarket.com"
FULL_SIZE = "1024x1024"  # the search page gives 480x320 thumbnails; the same photo exists in this size


def full_size(url: str) -> str:
    return re.sub(r"-\d+x\d+(\.\w+)$", rf"-{FULL_SIZE}\1", url)


def redux_state(page_html: str) -> dict:
    return next_page_props(page_html, "OnTheMarket")["initialReduxState"]


def strip_tags(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text or "")
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def days_since_added(label: str) -> int | None:
    """'Added today' / 'Added yesterday' -> 0 / 1. Other labels carry no usable date."""
    label = (label or "").lower()
    if "today" in label:
        return 0
    if "yesterday" in label:
        return 1
    return None


class OnTheMarket(Source):
    name = "onthemarket"

    def _search_url(self, slug: str, page: int) -> str:
        # OnTheMarket's robots.txt forbids price, radius and sort parameters, and only allows `page`.
        # So we fetch the plain area listing and apply price, bedrooms and distance ourselves.
        url = f"{BASE}/to-rent/property/{slug}/"
        return url + (f"?page={page}" if page > 1 else "")

    async def scan(
        self, criteria, http: PoliteClient, on_page: PageCallback, area: AreaHints | None = None
    ) -> ScanResult:
        slugs = area_slugs(criteria, area) or ["london"]
        # With several neighbouring areas, share the page budget between them.
        pages_each = max(1, MAX_PAGES // len(slugs))
        listings: dict[str, Listing] = {}
        capped = False
        notes = []
        scanned_any = False

        for slug in slugs:
            try:
                for page in range(1, pages_each + 1):
                    response = await http.get(self._search_url(slug, page))
                    results = redux_state(response.text)["results"]
                    for raw in results.get("list", []):
                        listing = self._parse(raw)
                        if listing:
                            listings[listing.key] = listing
                    await on_page(self.name, len(listings))
                    scanned_any = True
                    if not results.get("paginationControls", {}).get("next"):
                        break
                else:
                    capped = True
            except SourceBroken as error:
                if len(slugs) == 1:
                    raise
                notes.append(f"{slug}: {error}")

        if not scanned_any:
            raise SourceBroken("; ".join(notes) or "OnTheMarket had no page for this area")
        if capped:
            notes.append(f"stopped after {pages_each} page(s) per area")
        return ScanResult(list(listings.values()), not notes, "; ".join(notes))

    def _parse(self, raw: dict) -> Listing | None:
        price_text = raw.get("price") or ""
        monthly = re.search(r"£([\d,]+)\s*pcm", price_text)
        weekly = re.search(r"£([\d,]+)\s*pw", price_text)
        if monthly:
            price = monthly_price(int(monthly.group(1).replace(",", "")), "pcm")
        elif weekly:
            price = monthly_price(int(weekly.group(1).replace(",", "")), "pw")
        else:
            return None

        location = raw.get("location") or {}
        days = days_since_added(raw.get("days-since-added-reduced"))
        features = [str(feature) for feature in raw.get("features") or []]
        address = raw.get("address") or ""
        parts = [part.strip() for part in address.split(",")]

        return Listing(
            portal=self.name,
            source_id=str(raw["id"]),
            url=BASE + raw["details-url"],
            title=raw.get("property-title") or "",
            address=address,
            area=parts[0] if len(parts) < 3 else parts[-2] if parts[-2].lower() != "london" else parts[0],
            price_pcm=price,
            bedrooms=raw.get("bedrooms"),
            property_type=(raw.get("humanised-property-type") or "").lower() or None,
            furnishing=guess_furnishing(" ".join(features)),
            features=features,
            photos=[full_size(image["default"]) for image in raw.get("images") or [] if image.get("default")],
            lat=location.get("lat"),
            lon=location.get("lon"),
            added=iso_days_ago(days) if days is not None else None,
        )

    async def enrich(self, listing: Listing, http: PoliteClient) -> Listing:
        """The search page only has a teaser. The listing page has the full description and let details."""
        try:
            response = await http.get(listing.url)
            prop = redux_state(response.text)["property"]
        except Exception:
            return listing  # Keep the teaser; a broken detail page should not drop the listing.

        listing.description = strip_tags(prop.get("description", ""))
        details = (prop.get("lettingDetails") or {}).get("items") or []
        details_text = " ".join(details)
        listing.furnishing = guess_furnishing(details_text) or listing.furnishing
        available = re.search(r"Available from ([\w ]+)", details_text)
        if "Available now" in details_text:
            listing.available = "now"
        elif available:
            listing.available = available.group(1).strip()
        listing.features = list(dict.fromkeys(listing.features + details))

        # The search page shows only 5 photos; the listing page has them all.
        photos = [f"{image['prefix']}-{FULL_SIZE}.jpg" for image in prop.get("images") or [] if image.get("prefix")]
        listing.photos = photos or listing.photos
        listing.detailed = True
        return listing
