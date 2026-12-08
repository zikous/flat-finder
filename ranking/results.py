"""Read results and record renter feedback."""

from __future__ import annotations

from dataclasses import dataclass

from fetching import Blocked, Broken, Gone
from homes.duplicates import Duplicates
from homes.listings import Listing, Listings, Place
from hunt.sources.portal import Portal
from ranking.appraisals import Appraisals, Sort
from ranking.verdict import Appraisal
from searches.saved import NotFound, Searches

# --- Result cards ---


def card(listing: Listing, appraisal: Appraisal, position: Place | None = None) -> dict:
    """The small version of a result, used for live updates and lists."""
    place = position or listing.place
    point = place.point if place else None
    return {
        "key": listing.key,
        "portal": listing.portal,
        "url": listing.url,
        "title": listing.title,
        "address": listing.address,
        "rent_pcm": listing.rent_pcm,
        "bedrooms": listing.bedrooms,
        "photos": [photo.url for photo in listing.photos if photo.kind == "photo"],
        "point": point.model_dump() if point else None,
        "verdict": appraisal.verdict,
        "score": appraisal.score,
        "headline": appraisal.headline,
        "complete": appraisal.complete,
        "travel": [j.reason for j in appraisal.judgements if j.group == "location" and j.outcome != "unknown"][:2],
        "caveats": appraisal.caveats[:2],
    }


@dataclass
class Results:
    searches: Searches
    appraisals: Appraisals
    listings: Listings
    duplicates: Duplicates
    portals: list[Portal]

    def list(
        self,
        search_id: int,
        verdicts: list[str] | None = None,
        sort: Sort = "score",
        saved_only: bool = False,
        include_dismissed: bool = False,
        limit: int = 100,
    ) -> dict:
        """Appraised listings of a search, best first, with how many there are of each verdict."""
        self.searches.get(search_id)
        rows = self.appraisals.results(
            search_id,
            verdicts or ["match", "maybe"],
            sort,
            saved_only,
            include_dismissed,
            limit,
        )
        return {"counts": self.appraisals.counts(search_id), "items": self._cards(rows)}

    def near_misses(self, search_id: int) -> list[dict]:
        """Which limits, raised a little, would let refused homes through, and how many."""
        self.searches.get(search_id)
        return self.appraisals.near_misses(search_id)

    def _cards(self, rows: list[dict]) -> list[dict]:
        keys = [row["listing_key"] for row in rows]
        elsewhere = self.duplicates.others(keys)
        drops = self.listings.price_drops(keys)
        return [self._card(row, elsewhere[key], drops.get(key, 0)) for row, key in zip(rows, keys)]

    @staticmethod
    def _card(row: dict, also_on: list[dict], drop: int) -> dict:
        listing = Listing.model_validate(row["listing"])
        result = card(listing, Appraisal.model_validate(row["appraisal"]))
        return {
            **result,
            "state": row["state"],
            "note": row["note"],
            "removed": row["removed_at"] is not None,
            "first_seen": row["first_seen"],
            "price_drop": drop,
            "also_on": also_on,  # the same home on other portals, or relisted
        }

    async def listing(self, search_id: int, key: str) -> dict:
        """Everything about one listing for this search: full photos, the criterion-by-criterion appraisal,
        what the assistant saw in the photos, price history and the renter's note."""
        row = self.appraisals.one(search_id, key)
        if row is None:
            raise NotFound("That listing is not in this search")
        listing = Listing.model_validate(row["listing"])
        if not listing.detailed:
            portal = next((p for p in self.portals if p.name == listing.portal), None)
            try:
                opened = await portal.open(listing.model_copy(deep=True)) if portal else listing
                listing, _ = self.listings.save(opened)
            except (Blocked, Broken, Gone):
                pass
        history = self.listings.price_history(key)
        drop = max(0, history[-2]["rent"] - history[-1]["rent"]) if len(history) >= 2 else 0
        return {
            "listing": listing.model_dump(),
            "appraisal": row["appraisal"],
            "card": self._card({**row, "listing": listing.model_dump()}, self.duplicates.others([key])[key], drop),
            "price_history": history,
            "feedback": {"state": row["state"], "note": row["note"]},
        }

    def give_feedback(self, search_id: int, key: str, state: str | None = None, note: str | None = None) -> dict:
        """Save or dismiss a listing (state: saved, dismissed or none) and/or attach a note. Notes and choices
        teach the assistant this renter's taste for the next readings."""
        if state not in (None, "none", "saved", "dismissed"):
            raise ValueError("state must be saved, dismissed or none")
        return self.appraisals.set_feedback(search_id, key, state, note)
