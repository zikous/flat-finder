"""Filtering and scoring."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone

from models import Criteria, Evidence, Listing, Qualitative, Verdict

WEIGHTS = {"price": 35, "preferences": 30, "freshness": 15, "proximity": 20}
DEFAULT_DISTANCE_SCALE_KM = 5.0  # how far "far" is when the renter gave no distance limit
MAYBE_THRESHOLD = 50
RENT_TOLERANCE = 0.05  # a rent up to 5% over budget is still shown (as a "maybe")
DISTANCE_TOLERANCE = 0.10  # a distance up to 10% over the limit is still shown (as a "maybe")


def over_budget(price: int, criteria: Criteria) -> bool:
    return bool(criteria.max_rent and price > criteria.max_rent * (1 + RENT_TOLERANCE))


def too_far(distance_km: float | None, criteria: Criteria) -> bool:
    limit = criteria.max_distance_km
    return bool(limit and distance_km is not None and distance_km > limit * (1 + DISTANCE_TOLERANCE))


@dataclass
class Position:
    """Where a listing is, as far as we know."""

    status: str  # "ok", "unlocatable", "geocoder_down" or "unset"
    distance_km: float | None = None
    approximate: bool = False  # True when we only know the area, not the exact address


def hard_rejections(listing: Listing, criteria: Criteria) -> list[str]:
    """Reasons this listing can never match. Empty list means it passes."""
    reasons = []
    price = listing.price_pcm

    not_a_home = ("garage", "parking space", "parking", "storage", "lock-up", "land ")
    if any(word in f"{listing.title} {listing.property_type or ''}".lower() for word in not_a_home):
        reasons.append("Not a home (garage, parking or storage)")

    if price is None:
        reasons.append("No rent listed")
    else:
        if over_budget(price, criteria):
            reasons.append(f"£{price:,} is over the £{criteria.max_rent:,} budget")
        if criteria.min_rent and price < criteria.min_rent:
            reasons.append(f"£{price:,} is under the £{criteria.min_rent:,} minimum")

    beds = listing.bedrooms
    if beds is not None:
        if criteria.min_bedrooms is not None and beds < criteria.min_bedrooms:
            reasons.append(f"{beds} bedroom{'s' if beds != 1 else ''}, wanted at least {criteria.min_bedrooms}")
        if criteria.max_bedrooms is not None and beds > criteria.max_bedrooms:
            reasons.append(f"{beds} bedrooms, wanted at most {criteria.max_bedrooms}")

    wanted_type = criteria.property_type
    if wanted_type != "any" and listing.property_type:
        if not _type_matches(wanted_type, listing):
            reasons.append(f"It is a {listing.property_type}, wanted a {wanted_type}")

    if criteria.furnishing != "either" and listing.furnishing and listing.furnishing != criteria.furnishing:
        reasons.append(f"It is {listing.furnishing}, wanted {criteria.furnishing}")

    if criteria.available_by and listing.available and listing.available != "now":
        if _is_date(listing.available) and listing.available > criteria.available_by:
            reasons.append(f"Available from {listing.available}, after your {criteria.available_by} deadline")

    searchable = f"{listing.address} {listing.area} {listing.title}".lower()
    for excluded in criteria.excluded_areas:
        if excluded.lower() in searchable:
            reasons.append(f"In {excluded}, which you excluded")

    if listing.is_room and not criteria.room_search:
        reasons.append("It is a room in a shared home")

    return reasons


def _type_matches(wanted: str, listing: Listing) -> bool:
    actual = (listing.property_type or "").lower()
    text = f"{listing.title} {actual}".lower()
    if wanted == "studio":
        return "studio" in text or listing.bedrooms == 0
    if wanted == "flat":
        return any(word in text for word in ("flat", "apartment", "maisonette", "studio"))
    if wanted == "house":
        return any(word in text for word in ("house", "terrace", "detached", "bungalow", "cottage", "mews"))
    if wanted == "room":
        return listing.is_room
    return True


def _is_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
        return True
    except ValueError:
        return False


def distance_rejection(position: Position, criteria: Criteria) -> str | None:
    """Reject on distance, if the renter set a limit and we could measure it."""
    if too_far(position.distance_km, criteria):
        return f"{position.distance_km:.1f} km away, over your {criteria.max_distance_km:g} km limit"
    return None


def price_score(price: int, max_rent: int | None) -> float:
    """100 when comfortably under budget, falling to 40 right at the budget."""
    if not max_rent:
        return 70
    ratio = price / max_rent
    if ratio <= 0.7:
        return 100
    return max(0.0, 100 - (ratio - 0.7) / 0.3 * 60)


def freshness_score(added: str | None) -> float:
    """100 for listings from the last day, falling to 0 after 30 days. Unknown age scores 50."""
    if not added:
        return 50
    try:
        added_at = datetime.fromisoformat(added.replace("Z", "+00:00"))
    except ValueError:
        return 50
    if added_at.tzinfo is None:
        added_at = added_at.replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - added_at).total_seconds() / 86400
    if days <= 1:
        return 100
    return max(0.0, 100 - (days - 1) / 29 * 100)


def proximity_score(distance_km: float, criteria: Criteria) -> float:
    scale = criteria.max_distance_km or DEFAULT_DISTANCE_SCALE_KM
    return max(0.0, 100 - distance_km / scale * 100)


def preference_score(criteria: Criteria, qualitative: Qualitative | None) -> float:
    """How well the listing fits the weighted preferences (met counts fully, unknown counts a little)."""
    if not criteria.preferences:
        return 75
    if qualitative is None:
        return 50  # we could not check, so stay neutral

    # If a preference has several answers, the photo counts over the description.
    status_by_text: dict[str, str] = {}
    for item in sorted(qualitative.evidence, key=lambda item: item.source == "photo"):
        status_by_text[item.preference.lower()] = item.status
    earned = 0.0
    possible = 0.0
    for preference in criteria.preferences:
        status = status_by_text.get(preference.text.lower(), "unknown")
        points = {"met": 1.0, "unknown": 0.35, "unmet": 0.0}[status]
        earned += points * preference.weight
        possible += preference.weight
    return earned / possible * 100


def combine(parts: dict[str, float | None]) -> float:
    """Weighted average. A part set to None (no location, say) hands its weight to the others."""
    used = {name: WEIGHTS[name] for name, value in parts.items() if value is not None}
    total_weight = sum(used.values())
    return sum(parts[name] * weight for name, weight in used.items()) / total_weight


def evaluate(
    listing: Listing,
    criteria: Criteria,
    position: Position,
    qualitative: Qualitative | None,
    threshold: int = 70,
) -> Verdict:
    """Combine filters and scores into match / maybe / reject with reasons."""
    rejections = hard_rejections(listing, criteria)
    far_reason = distance_rejection(position, criteria)
    if far_reason:
        rejections.append(far_reason)
    if qualitative:
        rejections += [f"Deal-breaker: {item}" for item in qualitative.deal_breakers_hit]
        rejections += [f"Missing must-have: {item}" for item in qualitative.must_haves_missing]

    # Score even rejected listings, so the detail view can show why they scored low.
    breakdown = {
        "price": price_score(listing.price_pcm, criteria.max_rent) if listing.price_pcm else 0,
        "preferences": preference_score(criteria, qualitative),
        "freshness": freshness_score(listing.added),
        "proximity": proximity_score(position.distance_km, criteria) if position.distance_km is not None else None,
    }
    score = round(combine(breakdown), 1)

    reasons: list[str] = []
    caveats: list[str] = []

    if criteria.has_location_scope() and not criteria.all_london and position.distance_km is None:
        if position.status == "geocoder_down":
            caveats.append("Distance not checked: the map service was unreachable")
        elif position.status == "unlocatable":
            caveats.append("Address could not be located on the map")
    if position.approximate and criteria.max_distance_km:
        caveats.append("Distance is approximate (based on the area, not the exact address)")
    stretched = False
    if listing.price_pcm and criteria.max_rent and listing.price_pcm > criteria.max_rent:
        caveats.append(f"£{listing.price_pcm - criteria.max_rent:,} over your budget, within tolerance")
        stretched = True
    if criteria.max_distance_km and position.distance_km and position.distance_km > criteria.max_distance_km:
        caveats.append(f"{position.distance_km:.1f} km away, slightly over your {criteria.max_distance_km:g} km limit")
        stretched = True
    if criteria.preferences and qualitative is None:
        caveats.append("Preferences not checked: the AI assistant was unavailable")
    evidence = qualitative.evidence if qualitative else []
    must_haves = {item.lower() for item in criteria.must_haves}
    unconfirmed = [
        item.preference for item in evidence if item.status == "unknown" and item.preference.lower() in must_haves
    ]
    caveats.extend(f"Could not confirm: {item}" for item in unconfirmed)

    strict_unverified = bool(
        criteria.strict_distance and criteria.max_distance_km and (position.approximate or position.distance_km is None)
    )

    if rejections:
        verdict = "reject"
        reasons = rejections
    elif score < MAYBE_THRESHOLD:
        verdict = "reject"
        reasons = [f"Scored {score:.0f}/100, below {MAYBE_THRESHOLD}"]
    elif score >= threshold and not unconfirmed and not strict_unverified and not stretched:
        verdict = "match"
    else:
        verdict = "maybe"
        if strict_unverified:
            reasons.append("Exact location unknown, and you asked for strict distance checking")
        reasons += caveats

    risks = qualitative.risks if qualitative else []
    headline = _headline(verdict, reasons, evidence, position)

    return Verdict(
        verdict=verdict,
        score=score,
        breakdown={name: round(value, 1) for name, value in breakdown.items() if value is not None},
        reasons=reasons or _fit_reasons(evidence, position),
        headline=headline,
        risks=risks,
        evidence=evidence,
        photo_notes=qualitative.photo_notes if qualitative else [],
        distance_km=round(position.distance_km, 2) if position.distance_km is not None else None,
        location_status=position.status,
    )


def _fit_reasons(evidence: list[Evidence], position: Position) -> list[str]:
    reasons = [
        f"{item.preference}: {item.quote}" if item.quote else item.preference
        for item in evidence
        if item.status == "met"
    ]
    if position.distance_km is not None:
        reasons.append(f"{position.distance_km:.1f} km from your location")
    return reasons or ["Fits your budget and requirements"]


def _headline(verdict: str, reasons: list[str], evidence: list[Evidence], position: Position) -> str:
    """One specific sentence for the listing card."""
    if verdict == "reject":
        return reasons[0] if reasons else "Does not fit"
    met = next((item for item in evidence if item.status == "met"), None)
    if met:
        return f"{met.preference}: “{met.quote}”" if met.quote else f"{met.preference} confirmed"
    if verdict == "maybe" and reasons:
        return reasons[0]
    if position.distance_km is not None:
        return f"{position.distance_km:.1f} km away and within budget"
    return "Within budget and meets your requirements"


def evaluation_key(listing: Listing, criteria_version: int, threshold: int) -> str:
    """Changes when the listing text, price or the search criteria change: the cue to re-evaluate."""
    relevant = [
        listing.price_pcm,
        listing.bedrooms,
        listing.furnishing,
        listing.available,
        listing.description,
        listing.features,
        listing.lat,
        listing.lon,
        criteria_version,
        threshold,
    ]
    return hashlib.sha256(json.dumps(relevant, default=str).encode()).hexdigest()[:16]
