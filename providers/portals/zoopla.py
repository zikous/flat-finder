"""Zoopla lettings.

Zoopla puts a Cloudflare challenge in front of its pages. We do not try to get around it: when the
challenge appears the client raises SourceBlocked and the run carries on with the other portals.
If Zoopla does answer (for example from some home connections), the cards are read from the page HTML.
The card layout follows the structure described in Scrapfly's public Zoopla guide.
"""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from models import AreaHints, Criteria, Listing
from providers.fetch import PoliteClient, SourceBroken

from .base import MAX_PAGES, PageCallback, ScanResult, Source, area_slugs, guess_furnishing, monthly_price

BASE = "https://www.zoopla.co.uk"
PAGE_SIZE = 25


class Zoopla(Source):
    name = "zoopla"

    def _search_url(self, criteria: Criteria, slug: str, page: int) -> str:
        params = [
            f"price_max={criteria.max_rent}",
            "price_frequency=per_month",
            "results_sort=newest_listings",
            f"page_size={PAGE_SIZE}",
        ]
        if criteria.min_rent:
            params.append(f"price_min={criteria.min_rent}")
        if criteria.min_bedrooms is not None:
            params.append(f"beds_min={criteria.min_bedrooms}")
        if criteria.max_bedrooms is not None:
            params.append(f"beds_max={criteria.max_bedrooms}")
        if criteria.furnishing != "either":
            params.append(f"furnished_state={criteria.furnishing}")
        if page > 1:
            params.append(f"pn={page}")
        return f"{BASE}/to-rent/property/{slug}/?" + "&".join(params)

    async def scan(
        self, criteria: Criteria, http: PoliteClient, on_page: PageCallback, area: AreaHints | None = None
    ) -> ScanResult:
        slug = (area_slugs(criteria, area) or ["london"])[0]
        listings: dict[str, Listing] = {}
        complete = False
        note = f"stopped after {MAX_PAGES} pages"

        for page in range(1, MAX_PAGES + 1):
            response = await http.get(self._search_url(criteria, slug, page))
            soup = BeautifulSoup(response.text, "html.parser")
            cards = soup.select("div[data-testid='regular-listings'] > div")

            for card in cards:
                listing = self._parse(card)
                if listing:
                    listings[listing.key] = listing
            await on_page(self.name, len(listings))

            total = self._result_count(soup)
            if total is None and not cards:
                raise SourceBroken("Zoopla returned an unrecognised results page")
            if total is None:
                note = "Zoopla result count unavailable"
                break
            if not cards or page * PAGE_SIZE >= total:
                complete = len(listings) == total
                note = "" if complete else "Zoopla returned fewer readable results than expected"
                break

        return ScanResult(list(listings.values()), complete, note)

    @staticmethod
    def _result_count(soup: BeautifulSoup) -> int | None:
        tag = soup.find("script", id="__ZAD_TARGETING__")
        try:
            count = int(json.loads(tag.string)["search_results_count"]) if tag else None
        except (ValueError, KeyError, TypeError):
            return None
        return count if count is not None and count >= 0 else None

    def _parse(self, card) -> Listing | None:
        link = card.find("a", href=re.compile(r"/to-rent/details/\d+"))
        price_tag = card.select_one("p[data-testid='listing-price']")
        if not link or not price_tag:
            return None

        listing_id = re.search(r"/details/(\d+)", link["href"]).group(1)
        price_text = price_tag.get_text(" ", strip=True)
        monthly = re.search(r"£\s*([\d,]+(?:\.\d+)?)\s*(?:pcm|per month)\b", price_text, re.I)
        weekly = re.search(r"£\s*([\d,]+(?:\.\d+)?)\s*(?:pw|per week)\b", price_text, re.I)
        amount = monthly or weekly or re.fullmatch(r"£\s*([\d,]+(?:\.\d+)?)", price_text)
        if not amount:
            return None
        price_pcm = monthly_price(float(amount[1].replace(",", "")), "pw" if amount is weekly else "pcm")

        address = card.find("address")
        card_text = card.get_text(" ", strip=True)
        beds = re.search(r"(\d+)\s*beds?", card_text)
        image = card.select_one("picture source")
        photo = image["srcset"].split(":p")[0].split(" ")[0] if image and image.get("srcset") else None
        address_text = address.get_text(strip=True) if address else ""
        listed_on = re.search(r"Listed on (\d{1,2} \w+ \d{4})", card_text)

        return Listing(
            portal=self.name,
            source_id=listing_id,
            url=f"{BASE}/to-rent/details/{listing_id}/",
            title=link.get("aria-label") or address_text,
            address=address_text,
            area=address_text.split(",")[0] if address_text else "",
            price_pcm=price_pcm,
            bedrooms=int(beds.group(1)) if beds else (0 if "studio" in card_text.lower() else None),
            furnishing=guess_furnishing(card_text),
            description=card_text[:600],
            photos=[photo] if photo else [],
            added=_parse_listed_on(listed_on.group(1)) if listed_on else None,
        )


def _parse_listed_on(text: str) -> str | None:
    from datetime import datetime

    try:
        return datetime.strptime(text, "%d %B %Y").isoformat()
    except ValueError:
        return None
