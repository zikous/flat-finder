"""Criteria: the things a renter cares about, each able to judge a listing from its dossier.

A criterion says which facts it `needs` (so the appraiser can find them out, cheapest first), judges the dossier
(`judge` returns None while what is known is not yet enough to decide), and says how high it could still score
(`best_case`) so listings that can no longer reach the shortlist are left alone.

`criteria_for` turns a wishlist into criteria and shares the score between them: price, location, how well the home
fits the request, the wishes, freshness and size. Criteria with no weight are filters: they rule homes out but
do not change the score of the rest.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime, timezone

from homes.listings import MIN_SQFT
from places.geometry import Point, Zones
from places.travel import Travel
from ranking.appraisal import Group, Judgement, Outcome
from ranking.dossier import PAGE, PLACE, READING, Dossier, Fact, trip_to
from ranking.reading import Check, Reading
from searches.wishlist import Destination, Wish, WishKind, Wishlist, Zone

# How the score is shared between the groups. A group the wishlist does not use leaves the others to share it.
PRICE, LOCATION, FIT, WISHES, FRESHNESS, SIZE = 25, 25, 10, 30, 5, 5
# How sure we are of a distance, by how precisely the home is placed.
SURE_OF_PLACE = {"exact": 1.0, "street": 0.9, "outcode": 0.5, "area": 0.4, "unknown": 0.0}
SURE = 0.7  # a must-have or a deal-breaker only rules a home out when the assistant is at least this sure


class Criterion:
    id = ""
    label = ""
    group: Group = "filters"
    hard = True  # when it fails, the home is ruled out
    needs: tuple[Fact, ...] = ()

    def __init__(self, weight: float = 0):
        self.weight = weight

    def judge(self, dossier: Dossier) -> Judgement | None:
        raise NotImplementedError

    def best_case(self, dossier: Dossier) -> float:
        """The highest value (0-100) this criterion could still give."""
        return 100

    def next_need(self, dossier: Dossier) -> Fact | None:
        return next((fact for fact in self.needs if not dossier.knows(fact)), None)

    def judgement(self, outcome: Outcome, value: float, reason: str, **more) -> Judgement:
        return Judgement(
            criterion=self.id,
            label=self.label,
            group=self.group,
            outcome=outcome,
            value=round(value, 1),
            reason=reason,
            hard=self.hard,
            **more,
        )

    def unknown(self, reason: str, **more) -> Judgement:
        return self.judgement("unknown", 50, reason, **{"confidence": 0, **more})


# --- Money ---


class Budget(Criterion):
    group = "price"

    def __init__(self, low: int | None, high: int, tolerance_pct: float, weight: float):
        super().__init__(weight)
        self.id, self.label = "budget", f"Up to £{high:,} a month"
        self.low, self.high, self.tolerance = low, high, tolerance_pct / 100

    def judge(self, dossier: Dossier) -> Judgement:
        rent = dossier.listing.rent_pcm
        limit = self.high * (1 + self.tolerance)
        if rent is None:
            return self.judgement("fail", 0, "No rent listed")
        if self.low and rent < self.low:
            return self.judgement("fail", 0, f"£{rent:,} is under your £{self.low:,} minimum")
        if rent > limit:
            return self.judgement(
                "fail", 0, f"£{rent:,} is over your £{self.high:,} budget", raise_by=_raise_to_fit(rent, self)
            )
        ratio = rent / self.high
        if rent > self.high:
            value = 50 * (limit - rent) / (limit - self.high)
            return self.judgement("stretch", value, f"£{rent - self.high:,} over your budget (within tolerance)")
        value = 100 if ratio <= 0.75 else 100 - (ratio - 0.75) / 0.25 * 50
        return self.judgement("pass", value, f"£{rent:,} a month, £{self.high - rent:,} under budget")


# --- The home itself, as the portal describes it ---


class Bedrooms(Criterion):
    def __init__(self, low: int | None, high: int | None):
        super().__init__()
        self.id, self.low, self.high = "bedrooms", low, high
        if low is not None and high is not None and low != high:
            self.label = f"{low} to {high} bedrooms"
        elif low is not None:
            self.label = f"{low}{'' if high == low else '+'} bedroom{'s' if low != 1 else ''}"
        else:
            self.label = f"At most {high} bedrooms"

    def judge(self, dossier: Dossier) -> Judgement:
        listing = dossier.listing
        count = 0 if listing.bedrooms is None and listing.kind == "studio" else listing.bedrooms
        if count is None:
            return self.unknown("Bedrooms not stated")
        if self.low is not None and count < self.low:
            return self.judgement("fail", 0, f"{count} bedroom(s), you want at least {self.low}")
        if self.high is not None and count > self.high:
            return self.judgement("fail", 0, f"{count} bedrooms, you want at most {self.high}")
        return self.judgement("pass", 100, f"{count} bedroom(s)")


KIND_WORDS = {
    "studio": ("studio",),
    "flat": ("flat", "apartment", "maisonette", "penthouse", "studio"),
    "house": ("house", "terrace", "detached", "bungalow", "cottage", "mews", "town house"),
}
NOT_A_HOME = ("garage", "parking", "storage", "lock-up", "land for", "office")


class HomeKind(Criterion):
    """The kinds chosen add up: "flat" and "a room" means a flat, or a room in a shared home."""

    def __init__(self, kinds: Sequence[str], rooms: bool):
        super().__init__()
        self.id, self.kinds, self.rooms = "kind", kinds, rooms
        homes = " or ".join(kinds) if kinds else ("" if rooms else "A whole home")
        label = " or ".join(part for part in (homes, "a room in a shared home" if rooms else "") if part)
        self.label = label[0].upper() + label[1:]

    def judge(self, dossier: Dossier) -> Judgement:
        listing = dossier.listing
        text = f"{listing.title} {listing.kind or ''}".lower()
        if any(word in text for word in NOT_A_HOME):
            return self.judgement("fail", 0, "Not a home (garage, parking, storage or office)")
        if listing.is_room:
            if self.rooms:
                return self.judgement("pass", 100, "A room in a shared home")
            return self.judgement("fail", 0, "A room in a shared home")
        if self.rooms and not self.kinds:
            return self.judgement("fail", 0, "A whole home, you want a room")
        if self.kinds and not any(word in text for kind in self.kinds for word in KIND_WORDS[kind]):
            if listing.kind:
                return self.judgement("fail", 0, f"It is a {listing.kind}")
            return self.unknown("Type of home not stated")
        return self.judgement("pass", 100, (listing.kind or "home").capitalize())


class Furnishing(Criterion):
    needs = (PAGE,)

    def __init__(self, wanted: str):
        super().__init__()
        self.id, self.wanted, self.label = "furnishing", wanted, wanted.capitalize()

    def judge(self, dossier: Dossier) -> Judgement | None:
        actual = dossier.listing.furnishing
        if actual is None:
            return self.unknown("Furnishing not stated") if dossier.page_read else None
        if actual in ("part-furnished", self.wanted):
            return self.judgement("pass", 100, actual.capitalize())
        return self.judgement("fail", 0, f"{actual.capitalize()}, you want {self.wanted}")


class MoveIn(Criterion):
    needs = (PAGE,)

    def __init__(self, by: str):
        super().__init__()
        self.id, self.by, self.label = "move-in", by, f"Move in by {by}"

    def judge(self, dossier: Dossier) -> Judgement | None:
        available = dossier.listing.available
        if available is None:
            return self.unknown("Availability not stated") if dossier.page_read else None
        if available == "now" or available <= self.by:
            return self.judgement("pass", 100, "Available now" if available == "now" else f"Available {available}")
        return self.judgement("fail", 0, f"Available from {available}, after {self.by}")


class Fresh(Criterion):
    id, label, group, hard = "fresh", "Recently listed", "freshness", False

    def judge(self, dossier: Dossier) -> Judgement:
        when = _when(dossier.listing.added)
        if when is None:
            return self.unknown("Listing date unknown", confidence=0.3)
        days = max(0.0, (datetime.now(timezone.utc) - when).total_seconds() / 86400)
        value = 100 if days <= 1 else max(0, 100 - (days - 1) / 29 * 100)
        return self.judgement("pass", value, "Listed today" if days < 1 else f"Listed {int(days)} day(s) ago")


TYPICAL_SQFT = {0: 400, 1: 520, 2: 750, 3: 1000, 4: 1300}  # by bedrooms


class Size(Criterion):
    id, label, group, hard = "size", "Size", "size", False
    needs = (PAGE,)

    def judge(self, dossier: Dossier) -> Judgement | None:
        listing = dossier.listing
        if not listing.size_sqft or listing.size_sqft < MIN_SQFT:  # older listings may still hold a placeholder
            return self.unknown("Size not stated") if dossier.page_read else None
        typical = TYPICAL_SQFT.get(min(listing.bedrooms or 1, 4), 520)
        value = max(0, min(100, 50 + (listing.size_sqft / typical - 1) * 125))
        return self.judgement("pass", value, f"{listing.size_sqft:,} sq ft (typical: about {typical:,})")


# --- Where it is ---


class Reach(Criterion):
    """A distance or a journey time that must stay under a limit, with some tolerance."""

    group = "location"
    unit = ""

    def __init__(self, destination: Destination, limit: float, weight: float):
        super().__init__(weight)
        assert destination.point is not None
        self.destination, self.limit, self.origin = destination, limit, destination.point
        self.tolerance = destination.tolerance_pct / 100

    def measure(self, dossier: Dossier) -> tuple[float, str, float] | None:
        """How far the home is: the amount, how to say it, how sure we are. None while it is not known."""
        raise NotImplementedError

    def judge(self, dossier: Dossier) -> Judgement | None:
        measured = self.measure(dossier)
        if measured is None:
            return None
        amount, where, confidence = measured
        if amount > self.limit * (1 + self.tolerance):
            reason = f"{where}, over your {self.limit:g} {self.unit}"
            return self.judgement("fail", 0, reason, raise_by=_raise_to_fit(amount, self))
        outcome: Outcome = "stretch" if amount > self.limit else "pass"
        suffix = " (slightly over)" if outcome == "stretch" else ""
        return self.judgement(outcome, self.value_of(amount), where + suffix, confidence=confidence)

    def value_of(self, amount: float) -> float:
        """Full marks within half the limit, then down to half marks at the limit."""
        half = self.limit / 2
        return 100 if amount <= half else max(0, 100 - (amount - half) / half * 50)


class Near(Reach):
    needs = (PLACE,)
    unit = "km"

    def __init__(self, destination: Destination, weight: float):
        assert destination.max_km is not None
        super().__init__(destination, destination.max_km, weight)
        self.id = f"near:{destination.id}"
        self.label = f"Within {self.limit:g} km of {destination.label}"

    def measure(self, dossier: Dossier) -> tuple[float, str, float] | None:
        place = dossier.place
        if place is None:
            return None
        if place.point is None:
            return float("inf"), f"Location unknown, {self.destination.label} is a long way", 0
        km = place.point.km_to(self.origin)
        return km, f"{km:.1f} km from {self.destination.label}", SURE_OF_PLACE[place.precision]

    def judge(self, dossier: Dossier) -> Judgement | None:
        if dossier.place and dossier.place.point is None:
            return self.unknown("Location unknown")
        return super().judge(dossier)


class Commute(Reach):
    unit = "min"

    def __init__(self, destination: Destination, weight: float):
        assert destination.max_minutes is not None
        super().__init__(destination, destination.max_minutes, weight)
        self.id = f"commute:{destination.id}"
        how = {"transit": "by public transport", "cycle": "by bike", "walk": "on foot"}[destination.mode]
        self.label = f"{self.limit:g} min {how} to {destination.label}"
        self.needs = (PLACE, trip_to(destination.id))

    def fastest_possible(self, origin: Point) -> float:
        """A journey time nothing real can beat: rules homes out before the journey planner is asked."""
        return Travel.estimate(origin, self.origin, self.destination.mode).minutes * 0.45

    def judge(self, dossier: Dossier) -> Judgement | None:
        place = dossier.place
        if place is None:
            return None
        if place.point is None:
            return self.unknown("Location unknown")
        if self.fastest_possible(place.point) > self.limit * (1 + self.tolerance):
            return self.judgement("fail", 0, f"Too far from {self.destination.label} for {self.limit:g} min")
        return super().judge(dossier)

    def measure(self, dossier: Dossier) -> tuple[float, str, float] | None:
        trip = dossier.trips.get(self.destination.id)
        if trip is None or dossier.place is None:
            return None
        where = f"{trip.minutes} min to {self.destination.label}"
        if trip.summary:
            where += f" ({trip.summary})"
        if trip.estimated:
            where += ", estimated"
        sure = min(SURE_OF_PLACE[dossier.place.precision] + 0.2, 1) * (0.6 if trip.estimated else 1)
        return trip.minutes, where, sure

    def best_case(self, dossier: Dossier) -> float:
        if dossier.place is None or dossier.place.point is None:
            return 100
        return self.value_of(self.fastest_possible(dossier.place.point))


class InZones(Criterion):
    needs = (PLACE,)

    def __init__(self, include: list[Zone], avoid: list[Zone], weight: float):
        super().__init__(weight)
        self.id = "zones"
        self.group = "location" if weight else "filters"  # a distance or commute limit already scores the location
        names = [zone.label for zone in include]
        self.label = ("In " + ", ".join(names)) if names else "Outside " + ", ".join(z.label for z in avoid)
        self.zones = Zones([z.geometry for z in include if z.geometry], [z.geometry for z in avoid if z.geometry])

    def judge(self, dossier: Dossier) -> Judgement | None:
        place = dossier.place
        if place is None:
            return None
        if place.point is None:
            return self.unknown("Location unknown")
        if self.zones.inside_avoided(place.point):
            return self.judgement("fail", 0, "Inside an area you want to avoid")
        if not self.zones.inside_included(place.point):
            return self.judgement("fail", 0, "Outside the areas you chose")
        return self.judgement("pass", 100, self.label, confidence=SURE_OF_PLACE[place.precision])


# --- What the assistant sees in the text and photos ---


class Assessed(Criterion):
    """Something only the assistant's reading can tell: judged from one of its checks."""

    needs = (READING,)
    kind: WishKind = "must"
    text = ""

    def check_in(self, reading: Reading) -> Check | None:
        raise NotImplementedError

    def why_missing(self, check: Check) -> str:
        return f"Missing a must-have: {self.text}"

    def judge(self, dossier: Dossier) -> Judgement | None:
        if not dossier.read:
            return None
        check = self.check_in(dossier.reading) if dossier.reading else None
        if check is None:
            return self.unknown("Not checked")
        shown = {"confidence": check.confidence, "evidence": check.evidence, "photo": check.photo}
        if check.status == "unknown":
            return self.judgement("unknown", 50, "Not shown in the text or photos", **{**shown, "confidence": 0.3})

        found, sure = check.status == "met", check.confidence >= SURE
        if self.kind == "avoid":
            if found and sure:
                return self.judgement("fail", 0, f"Has what you want to avoid: {self.text}", **shown)
            if found:
                return self.judgement("unknown", 30, self.text, **shown)
            return self.judgement("pass", 100, self.label, **shown)
        if found:
            return self.judgement("pass", 100, self.label, **shown)
        if self.kind == "must" and sure:
            return self.judgement("fail", 0, self.why_missing(check), **shown)
        return self.judgement("unknown" if self.kind == "must" else "miss", 0, f"No {self.text}", **shown)


class FitsRequest(Assessed):
    """The home as a whole is what was asked for: not a studio sold as a one-bed, not a room in a shared flat."""

    id, label, group = "fit", "Is what you asked for", "look"
    text = "a home like the one you asked for"

    def check_in(self, reading: Reading) -> Check | None:
        return reading.fit

    def why_missing(self, check: Check) -> str:
        return check.evidence or f"Not {self.text}"


class Wished(Assessed):
    group = "wishes"

    def __init__(self, wish: Wish, weight: float):
        super().__init__(weight)
        self.wish, self.kind, self.text = wish, wish.kind, wish.text
        self.id = f"wish:{wish.id}"
        self.label = f"No {wish.text}" if wish.kind == "avoid" else wish.text
        self.hard = wish.kind in ("must", "avoid")

    def check_in(self, reading: Reading) -> Check | None:
        return reading.check(self.wish.id)


# --- Building them from a wishlist ---


def criteria_for(wishlist: Wishlist) -> list[Criterion]:
    criteria: list[Criterion] = [HomeKind(wishlist.kinds, wishlist.rooms)]
    budget, beds = wishlist.budget, wishlist.bedrooms
    if budget.max:
        criteria.append(Budget(budget.min, budget.max, budget.tolerance_pct, PRICE))
    if beds.min is not None or beds.max is not None:
        criteria.append(Bedrooms(beds.min, beds.max))
    if wishlist.furnishing != "any":
        criteria.append(Furnishing(wishlist.furnishing))
    if wishlist.move_in_by and _is_date(wishlist.move_in_by):
        criteria.append(MoveIn(wishlist.move_in_by))

    measured = [d for d in wishlist.destinations if d.point is not None and (d.max_minutes or d.max_km)]
    wanted_zones = [z for z in wishlist.zones if z.geometry and not z.avoid]
    avoided_zones = [z for z in wishlist.zones if z.geometry and z.avoid]
    zones_score = bool(wanted_zones) and not measured
    share = LOCATION / (len(measured) + zones_score or 1)  # the location's weight, shared by what measures it
    for destination in measured:
        criteria.append(Commute(destination, share) if destination.max_minutes else Near(destination, share))
    if wanted_zones or avoided_zones:
        criteria.append(InZones(wanted_zones, avoided_zones, share if zones_score else 0))

    criteria.append(FitsRequest(FIT))
    total = sum(wish.weight for wish in wishlist.wishes)
    criteria += [Wished(wish, WISHES * wish.weight / total) for wish in wishlist.wishes]
    criteria += [Fresh(FRESHNESS), Size(SIZE)]
    return criteria


def _raise_to_fit(amount: float, criterion: Criterion) -> float:
    """How much to raise the limit so that `amount` is no longer over it, counting the tolerance."""
    if isinstance(criterion, Budget):
        return float(math.ceil(amount / (1 + criterion.tolerance) - criterion.high))
    assert isinstance(criterion, Reach)
    needed = amount / (1 + criterion.tolerance) - criterion.limit
    return round(math.ceil(needed * 10) / 10, 1) if criterion.unit == "km" else float(math.ceil(needed))


def _when(text: str | None) -> datetime | None:
    try:
        when = datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _is_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
        return True
    except ValueError:
        return False
