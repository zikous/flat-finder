"""Criteria: one class per thing the renter cares about. Each knows which facts it needs and how to judge them.

Facts are named by plain strings (the appraisal module produces them):
    "listing"          the listing as currently known (always there; richer once "details" is learned)
    "details"          its own page has been read (full text, all photos, size, exact availability)
    "position"         where it is (market.listing.Place)
    "trip:<id>"        travel to destination <id> (places.travel.Trip)
    "wish:<id>"        what the assistant found about wish <id> (WishCheck)

`judge` returns None while the facts known so far can't decide. `best_case` is the highest value (0-100) the
criterion could still give, used to skip listings that can no longer reach the shortlist.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from homes.listings import MIN_SQFT, Listing, Place
from places.cities import City
from places.cities import city as city_named
from places.geometry import Point, Zones
from places.travel import Travel, Trip
from searches.wishlist import Destination, Wish, Wishlist, Zone

Outcome = Literal["pass", "stretch", "fail", "unknown"]
Group = Literal["price", "location", "wishes", "freshness", "size", "filters"]

# How much each group counts towards the score. Groups a wishlist doesn't use simply drop out.
GROUP_WEIGHTS = {"price": 25, "location": 25, "wishes": 35, "freshness": 10, "size": 5, "filters": 0}
# How sure we are of a distance, by how precisely the home is placed.
PRECISION_CONFIDENCE = {"exact": 1.0, "street": 0.9, "outcode": 0.5, "area": 0.4, "unknown": 0.0}
SURE = 0.7  # a must-have / deal-breaker only rejects a listing when the assistant is at least this sure


class WishCheck(BaseModel):
    """What the assistant found about one wish in one listing."""

    wish_id: str
    status: Literal["met", "unmet", "unknown"]
    confidence: float = Field(ge=0, le=1, description="0.9 explicit, 0.6 strongly implied, 0.3 weak hint")
    source: Literal["text", "photo", "none"] = "none"
    evidence: str = Field(default="", description="A word-for-word quote, or 'photo N: what is visible'")
    photo: int | None = Field(default=None, description="Photo number when the evidence is a photo")


class Judgement(BaseModel):
    criterion: str
    label: str
    group: Group
    outcome: Outcome
    value: float = 0  # 0-100
    confidence: float = 1
    reason: str = ""
    evidence: str = ""
    photo: int | None = None
    hard: bool = False
    raise_by: float | None = None  # a failed limit: how much more it would take for this home to stop failing


class Criterion:
    id = ""
    label = ""
    group: Group = "filters"
    hard = True
    needs: tuple[str, ...] = ("listing",)
    share = 1.0  # share of the group's weight, set when the wishlist is turned into criteria

    def judge(self, known: dict) -> Judgement | None:
        raise NotImplementedError

    def best_case(self, known: dict) -> float:
        return 100

    def missing(self, known: dict) -> str | None:
        """The next fact this criterion needs, or None if it has all it asked for."""
        return next((fact for fact in self.needs if fact not in known), None)

    def verdict(self, outcome: Outcome, value: float, reason: str, **extra) -> Judgement:
        return Judgement(
            criterion=self.id,
            label=self.label,
            group=self.group,
            outcome=outcome,
            value=round(value, 1),
            reason=reason,
            hard=self.hard,
            **extra,
        )


def _raise_to_fit(value: float, limit: float, tolerance: float, places: int = 0) -> float:
    """How much to raise `limit` so that `value` is no longer over it, counting the tolerance (rounded up)."""
    step = 10**-places
    return round(math.ceil((value / (1 + tolerance) - limit) / step) * step, places)


class Budget(Criterion):
    group = "price"

    def __init__(self, low: int | None, high: int, tolerance_pct: float, city: City):
        money = self.money = city.money
        self.id, self.label = "budget", f"Up to {money(high)} a month"
        self.low, self.high, self.tolerance = low, high, tolerance_pct / 100

    def judge(self, known: dict) -> Judgement:
        rent = known["listing"].rent_pcm
        if rent is None:
            return self.verdict("fail", 0, "No rent listed")
        if self.low and rent < self.low:
            return self.verdict("fail", 0, f"{self.money(rent)} is under your {self.money(self.low)} minimum")
        limit = self.high * (1 + self.tolerance)
        if rent > limit:
            return self.verdict(
                "fail",
                0,
                f"{self.money(rent)} is over your {self.money(self.high)} budget",
                raise_by=_raise_to_fit(rent, self.high, self.tolerance),
            )
        ratio = rent / self.high
        if ratio <= 0.75:
            value = 100
        elif ratio <= 1:
            value = 100 - (ratio - 0.75) / 0.25 * 50
        else:
            value = 50 * (limit - rent) / (limit - self.high)
        if rent > self.high:
            over = self.money(rent - self.high)
            return self.verdict("stretch", value, f"{over} over your budget (within tolerance)")
        return self.verdict("pass", value, f"{self.money(rent)} a month, {self.money(self.high - rent)} under budget")


class BedroomCount(Criterion):
    def __init__(self, low: int | None, high: int | None):
        self.id = "bedrooms"
        self.low, self.high = low, high
        if low is not None and high is not None and low != high:
            self.label = f"{low} to {high} bedrooms"
        elif low is not None:
            self.label = f"{low}{'' if high == low else '+'} bedroom{'s' if low != 1 else ''}"
        else:
            self.label = f"At most {high} bedrooms"

    def judge(self, known: dict) -> Judgement:
        listing: Listing = known["listing"]
        beds = listing.bedrooms
        if beds is None and listing.kind == "studio":
            beds = 0
        if beds is None:
            return self.verdict("unknown", 50, "Bedrooms not stated", confidence=0)
        if self.low is not None and beds < self.low:
            return self.verdict("fail", 0, f"{beds} bedroom(s), you want at least {self.low}")
        if self.high is not None and beds > self.high:
            return self.verdict("fail", 0, f"{beds} bedrooms, you want at most {self.high}")
        return self.verdict("pass", 100, f"{beds} bedroom(s)")


KIND_WORDS = {
    "studio": ("studio",),
    "flat": ("flat", "apartment", "maisonette", "penthouse", "studio"),
    "house": ("house", "terrace", "detached", "bungalow", "cottage", "mews", "town house"),
}
NOT_A_HOME = ("garage", "parking", "storage", "lock-up", "land for", "office")


class HomeKind(Criterion):
    """The kinds chosen add up: "flat" and "a room" means a flat, or a room in a shared home."""

    def __init__(self, kinds: Sequence[str], rooms: bool):
        self.id, self.kinds, self.rooms = "kind", kinds, rooms
        homes = " or ".join(kinds) if kinds else ("" if rooms else "A whole home")
        self.label = " or ".join(part for part in (homes, "a room in a shared home" if rooms else "") if part)
        self.label = self.label[0].upper() + self.label[1:]

    def judge(self, known: dict) -> Judgement:
        listing: Listing = known["listing"]
        text = f"{listing.title} {listing.kind or ''}".lower()
        if any(word in text for word in NOT_A_HOME):
            return self.verdict("fail", 0, "Not a home (garage, parking, storage or office)")
        if listing.is_room:
            if self.rooms:
                return self.verdict("pass", 100, "A room in a shared home")
            return self.verdict("fail", 0, "A room in a shared home")
        if self.rooms and not self.kinds:
            return self.verdict("fail", 0, "A whole home, you want a room")
        if self.kinds and not any(word in text for kind in self.kinds for word in KIND_WORDS[kind]):
            if listing.kind:
                return self.verdict("fail", 0, f"It is a {listing.kind}")
            return self.verdict("unknown", 50, "Type of home not stated", confidence=0)
        return self.verdict("pass", 100, (listing.kind or "home").capitalize())


class Furnished(Criterion):
    def __init__(self, wanted: str):
        self.id, self.wanted, self.label = "furnishing", wanted, wanted.capitalize()
        self.needs = ("listing", "details")

    def judge(self, known: dict) -> Judgement | None:
        actual = known["listing"].furnishing
        if actual is None:
            if "details" not in known:
                return None
            return self.verdict("unknown", 50, "Furnishing not stated", confidence=0)
        if actual == "part-furnished" or actual == self.wanted:
            return self.verdict("pass", 100, actual.capitalize())
        return self.verdict("fail", 0, f"{actual.capitalize()}, you want {self.wanted}")


class MoveIn(Criterion):
    def __init__(self, by: str):
        self.id, self.by, self.label = "move-in", by, f"Move in by {by}"
        self.needs = ("listing", "details")

    def judge(self, known: dict) -> Judgement | None:
        available = known["listing"].available
        if available is None:
            if "details" not in known:
                return None
            return self.verdict("unknown", 50, "Availability not stated", confidence=0)
        if available == "now" or available <= self.by:
            return self.verdict("pass", 100, "Available now" if available == "now" else f"Available {available}")
        return self.verdict("fail", 0, f"Available from {available}, after {self.by}")


class Near(Criterion):
    group = "location"
    needs = ("listing", "position")

    def __init__(self, destination: Destination):
        self.destination = destination
        self.id = f"near:{destination.id}"
        assert destination.point is not None and destination.max_km is not None
        self.point = destination.point
        self.label = f"Within {destination.max_km:g} km of {destination.label}"
        self.limit: float = destination.max_km
        self.tolerance = destination.tolerance_pct / 100

    def judge(self, known: dict) -> Judgement | None:
        place: Place | None = known.get("position")
        if place is None:
            return None  # not placed yet
        if place.point is None:
            return self.verdict("unknown", 50, "Location unknown", confidence=0)
        km = place.point.km_to(self.point)
        confidence = PRECISION_CONFIDENCE[place.precision]
        where = f"{km:.1f} km from {self.destination.label}"
        if km > self.limit * (1 + self.tolerance):
            return self.verdict(
                "fail",
                0,
                f"{where}, over your {self.limit:g} km limit",
                raise_by=_raise_to_fit(km, self.limit, self.tolerance, places=1),
            )
        value = 100 if km <= self.limit / 2 else max(0, 100 - (km - self.limit / 2) / (self.limit / 2) * 50)
        outcome = "stretch" if km > self.limit else "pass"
        return self.verdict(
            outcome, value, where + (" (slightly over)" if outcome == "stretch" else ""), confidence=confidence
        )


class Commute(Criterion):
    group = "location"

    def __init__(self, destination: Destination):
        self.destination = destination
        self.id = f"commute:{destination.id}"
        mode = {"transit": "by public transport", "cycle": "by bike", "walk": "on foot"}[destination.mode]
        assert destination.point is not None and destination.max_minutes is not None
        self.point = destination.point
        self.label = f"{destination.max_minutes} min {mode} to {destination.label}"
        self.limit: float = destination.max_minutes
        self.tolerance = destination.tolerance_pct / 100
        self.needs = ("listing", "position", f"trip:{destination.id}")

    def _optimistic_minutes(self, point: Point) -> float:
        """A travel time nothing real can beat: used to rule homes out before asking the journey planner."""
        fastest = Travel.estimate(point, self.point, self.destination.mode)
        return fastest.minutes * 0.45

    def judge(self, known: dict) -> Judgement | None:
        place: Place = known["position"]
        if place.point is None:
            return self.verdict("unknown", 50, "Location unknown", confidence=0)
        if self._optimistic_minutes(place.point) > self.limit * (1 + self.tolerance):
            return self.verdict("fail", 0, f"Too far from {self.destination.label} for {self.limit} min")
        trip: Trip | None = known.get(f"trip:{self.destination.id}")
        if trip is None:
            return None
        minutes = trip.minutes
        where = f"{minutes} min to {self.destination.label}" + (f" ({trip.summary})" if trip.summary else "")
        if trip.estimated:
            where += ", estimated"
        if minutes > self.limit * (1 + self.tolerance):
            return self.verdict(
                "fail",
                0,
                f"{where}, over your {self.limit} min",
                raise_by=_raise_to_fit(minutes, self.limit, self.tolerance),
            )
        half = self.limit / 2
        value = 100 if minutes <= half else max(0, 100 - (minutes - half) / half * 50)
        confidence = min(PRECISION_CONFIDENCE[place.precision] + 0.2, 1) * (0.6 if trip.estimated else 1)
        outcome = "stretch" if minutes > self.limit else "pass"
        return self.verdict(outcome, value, where, confidence=confidence)

    def best_case(self, known: dict) -> float:
        place: Place | None = known.get("position")
        if place is None or place.point is None:
            return 100
        minutes = self._optimistic_minutes(place.point)
        half = self.limit / 2
        return 100 if minutes <= half else max(0, 100 - (minutes - half) / half * 50)


class InZones(Criterion):
    group = "location"
    needs = ("listing", "position")

    def __init__(self, include: list[Zone], avoid: list[Zone], scores: bool):
        self.id = "zones"
        self.include, self.avoid = include, avoid
        names = [zone.label for zone in include]
        self.label = ("In " + ", ".join(names)) if names else "Outside " + ", ".join(z.label for z in avoid)
        self.zones = Zones([z.geometry for z in include if z.geometry], [z.geometry for z in avoid if z.geometry])
        if not scores:
            self.group = "filters"  # a distance or commute limit already scores the location

    def judge(self, known: dict) -> Judgement | None:
        place: Place | None = known.get("position")
        if place is None:
            return None  # not placed yet
        if place.point is None:
            return self.verdict("unknown", 50, "Location unknown", confidence=0)
        if self.zones.inside_avoided(place.point):
            return self.verdict("fail", 0, "Inside an area you want to avoid")
        if not self.zones.inside_included(place.point):
            return self.verdict("fail", 0, "Outside the areas you chose")
        return self.verdict("pass", 100, "Inside your chosen area", confidence=PRECISION_CONFIDENCE[place.precision])


class WishCriterion(Criterion):
    group = "wishes"

    def __init__(self, wish: Wish):
        self.wish = wish
        self.id = f"wish:{wish.id}"
        self.label = wish.text
        self.hard = wish.kind in ("must", "avoid")
        self.needs = ("listing", f"wish:{wish.id}")

    def judge(self, known: dict) -> Judgement | None:
        if f"wish:{self.wish.id}" not in known:
            return None
        check: WishCheck | None = known[f"wish:{self.wish.id}"]
        if check is None:
            return self.verdict("unknown", 50, "Not checked", confidence=0)
        extra = {"confidence": check.confidence, "evidence": check.evidence, "photo": check.photo}
        found = check.status == "met"
        if check.status == "unknown":
            return self.verdict("unknown", 50, "Not shown in the text or photos", **{**extra, "confidence": 0.3})

        if self.wish.kind == "avoid":
            if found and check.confidence >= SURE:
                return self.verdict("fail", 0, f"Has what you want to avoid: {self.wish.text}", **extra)
            return self.verdict("pass" if not found else "unknown", 100 if not found else 30, self.wish.text, **extra)
        if found:
            return self.verdict("pass", 100, self.wish.text, **extra)
        if self.wish.kind == "must" and check.confidence >= SURE:
            return self.verdict("fail", 0, f"Missing a must-have: {self.wish.text}", **extra)
        return self.verdict("unknown" if self.wish.kind == "must" else "pass", 0, f"No {self.wish.text}", **extra)


class Fresh(Criterion):
    id, label, group, hard = "fresh", "Recently listed", "freshness", False

    def judge(self, known: dict) -> Judgement:
        added = known["listing"].added
        if not added:
            return self.verdict("unknown", 50, "Listing date unknown", confidence=0.3)
        try:
            when = datetime.fromisoformat(added.replace("Z", "+00:00"))
        except ValueError:
            return self.verdict("unknown", 50, "Listing date unknown", confidence=0.3)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        days = max(0.0, (datetime.now(timezone.utc) - when).total_seconds() / 86400)
        value = 100 if days <= 1 else max(0, 100 - (days - 1) / 29 * 100)
        return self.verdict("pass", value, "Listed today" if days < 1 else f"Listed {int(days)} day(s) ago")


TYPICAL_SQFT = {0: 400, 1: 520, 2: 750, 3: 1000, 4: 1300}


class Roomy(Criterion):
    id, label, group, hard = "size", "Size", "size", False
    needs = ("listing", "details")

    def judge(self, known: dict) -> Judgement | None:
        listing: Listing = known["listing"]
        if not listing.size_sqft or listing.size_sqft < MIN_SQFT:  # older listings may still hold a placeholder
            if "details" not in known:
                return None
            return self.verdict("unknown", 50, "Size not stated", confidence=0)
        typical = TYPICAL_SQFT.get(min(listing.bedrooms or 1, 4), 520)
        ratio = listing.size_sqft / typical
        value = max(0, min(100, 50 + (ratio - 1) * 125))
        return self.verdict("pass", value, f"{listing.size_sqft:,} sq ft (typical: about {typical:,})")


def criteria_for(wishlist: Wishlist) -> list[Criterion]:
    found: list[Criterion] = [HomeKind(wishlist.kinds, wishlist.rooms)]
    if wishlist.budget.max:
        budget = wishlist.budget
        found.append(Budget(budget.min, budget.max, budget.tolerance_pct, city_named(wishlist.city)))
    if wishlist.bedrooms.min is not None or wishlist.bedrooms.max is not None:
        found.append(BedroomCount(wishlist.bedrooms.min, wishlist.bedrooms.max))
    if wishlist.furnishing != "any":
        found.append(Furnished(wishlist.furnishing))
    if wishlist.move_in_by and _is_date(wishlist.move_in_by):
        found.append(MoveIn(wishlist.move_in_by))

    measured = [d for d in wishlist.destinations if d.point is not None and (d.max_minutes or d.max_km)]
    for destination in measured:
        found.append(Commute(destination) if destination.max_minutes else Near(destination))
    zones = [z for z in wishlist.zones if z.geometry]
    if zones:
        include = [z for z in zones if not z.avoid]
        avoid = [z for z in zones if z.avoid]
        found.append(InZones(include, avoid, scores=not measured and bool(include)))

    wishes = [WishCriterion(wish) for wish in wishlist.wishes]
    found += wishes
    found += [Fresh(), Roomy()]

    # Split each group's weight among its criteria (wishes by their own weight).
    location = [c for c in found if c.group == "location"]
    for criterion in location:
        criterion.share = 1 / len(location)
    total = sum(w.wish.weight for w in wishes) or 1
    for criterion in wishes:
        criterion.share = criterion.wish.weight / total
    return found


def weight_of(criterion: Criterion) -> float:
    return GROUP_WEIGHTS[criterion.group] * criterion.share


def _is_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
        return True
    except ValueError:
        return False
