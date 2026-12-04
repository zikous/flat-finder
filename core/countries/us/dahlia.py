"""Open rental applications from the City and County of San Francisco's DAHLIA portal."""

import re
from datetime import datetime, timezone

from core.market.listing import Listing, Photo, Place
from core.market.portal import Page, Portal, strip_tags
from infra.http import Broken

BASE = "https://housing.sfgov.org"


class Dahlia(Portal):
    name = "us-sf-dahlia"
    label = "DAHLIA (San Francisco affordable rentals)"

    async def scan(self, filters, area):
        if not area.startswith("941"):
            yield Page(listings=[], last=True)
            return
        response = await self.http.get(f"{BASE}/api/v1/listings", cache_for=600)
        try:
            rows = response.json()["listings"]
            if not isinstance(rows, list):
                raise TypeError("expected listings array")
            homes = [
                home
                for row in rows
                if row.get("Building_Zip_Code") == area and _open_rental(row, datetime.now(timezone.utc))
                for home in self._offers(row)
            ]
        except (ValueError, KeyError, TypeError) as error:
            raise Broken("Could not read the DAHLIA rental feed") from error
        yield Page(listings=homes, last=True)

    async def open(self, listing):
        listing_id = listing.source_id.split("-", 1)[0]
        response = await self.http.get(f"{BASE}/api/v1/listings/{listing_id}", cache_for=3600)
        try:
            row = response.json()["listing"]
            if row["Id"] != listing_id:
                raise ValueError("unexpected listing")
            features = [
                f"{label}: {strip_tags(row[field])}"
                for field, label in (
                    ("Amenities", "Amenities"),
                    ("Accessibility", "Accessibility"),
                    ("Pet_Policy", "Pets"),
                    ("Parking_Information", "Parking"),
                    ("Utilities", "Utilities"),
                    ("Costs_Not_Included", "Additional costs"),
                    ("Required_Documents", "Application documents"),
                    ("Application_Due_Date", "Application deadline"),
                )
                if row.get(field)
            ]
            images = [
                image.get("displayImageURL") or image.get("Image_URL") for image in row.get("Listing_Images") or []
            ]
        except (ValueError, KeyError, TypeError) as error:
            raise Broken("Could not read the DAHLIA listing details") from error
        listing.features = features
        listing.photos = [
            Photo(url=url) for url in dict.fromkeys(images) if url and url.startswith("https://")
        ] or listing.photos
        listing.detailed = True
        return listing

    def _offers(self, row):
        summaries = row.get("unitSummaries") or {}
        for group in ("general", "reserved"):
            for unit in summaries.get(group) or []:
                if (unit.get("availability") or 0) <= 0:
                    continue
                kind = unit["unitType"]
                match = re.fullmatch(r"(\d+) BR", kind)
                bedrooms = int(match[1]) if match else 0 if kind == "Studio" else None
                low, high = unit.get("minMonthlyRent"), unit.get("maxMonthlyRent")
                terms = ["Income and household eligibility requirements apply. See the city listing before applying."]
                if group == "reserved":
                    terms.append("Reserved units with additional eligibility requirements.")
                if row.get("Reserved_community_type_Description"):
                    terms.append(row["Reserved_community_type_Description"])
                if low is not None and high is not None and high != low:
                    terms.append(f"Monthly rents range from ${low:,.0f} to ${high:,.0f} by unit and income tier.")
                title = f"{row['Name']} · {kind}"
                if low is not None and high != low:
                    title += f" from ${low:,.0f}"
                if group == "reserved":
                    title += " (reserved)"
                listing_id = row["listingID"]
                zipcode = row["Building_Zip_Code"]
                yield Listing(
                    portal=self.name,
                    source_id=f"{listing_id}-{group}-{kind}",
                    url=f"{BASE}/listings/{listing_id}",
                    title=title,
                    address=", ".join(
                        filter(
                            None,
                            (
                                row.get("Building_Street_Address"),
                                row.get("Building_City"),
                                row.get("Building_State"),
                                zipcode,
                            ),
                        )
                    ),
                    bedrooms=bedrooms,
                    kind="studio" if bedrooms == 0 else "apartment",
                    rent_pcm=round(low) if low is not None else None,
                    description=" ".join(terms),
                    place=Place(postcode=zipcode, outcode=zipcode),
                    photos=[Photo(url=row["imageURL"])] if row.get("imageURL") else [],
                )


def _open_rental(row, now):
    if row.get("Tenure") not in {"New rental", "Re-rental"} or row.get("Status") != "Active":
        return False
    if row.get("Listing_Type") == "Waitlist Listing" or (row.get("Units_Available") or 0) <= 0:
        return False
    deadline = row.get("Application_Due_Date")
    return datetime.fromisoformat(deadline) > now if deadline else row.get("Listing_Type") == "First Come, First Served"
