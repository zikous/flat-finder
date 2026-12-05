"""Project an appraised listing into a result card."""

from homes.listings import Listing, Place
from ranking.verdict import Appraisal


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
