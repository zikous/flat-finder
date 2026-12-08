"""What the renter wants, as plain data. The brief fills it; the renter can edit every part of it."""

from __future__ import annotations

import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from places.geometry import Point
from places.travel import Mode

DEFAULT_NEAR_KM = 3  # "near Victoria" with no limit given: within this distance of it
HomeKind = Literal["flat", "house", "studio"]
WishKind = Literal["must", "nice", "avoid"]


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or new_id()


class Budget(BaseModel):
    max: int | None = Field(default=None, description="Highest rent in GBP per calendar month")
    min: int | None = Field(default=None, description="Lowest rent in GBP per calendar month, rarely given")
    tolerance_pct: float = Field(default=5, description="How far over `max` is still shown, as a 'maybe'")


class Bedrooms(BaseModel):
    min: int | None = None
    max: int | None = None


class Destination(BaseModel):
    """A place that matters: "near Victoria", "35 minutes from work"."""

    id: str = Field(default_factory=new_id)
    label: str = Field(description="Short name, e.g. 'work' or 'Victoria'")
    query: str = Field(description="What to look up on the map: a place, station, street or postcode")
    point: Point | None = Field(default=None, description="Leave unset; filled in by looking up `query`")
    max_km: float | None = Field(default=None, description="Straight-line distance limit in km")
    max_minutes: int | None = Field(default=None, description="Door-to-door travel time limit")
    mode: Mode = "transit"
    tolerance_pct: float = 10
    reach: dict | None = Field(default=None, description="Leave unset; the area reachable in time (GeoJSON)")
    reach_basis: str | None = Field(default=None, description="Leave unset")

    def reach_key(self) -> str | None:
        """What the reach area depends on; when this changes, the area is worked out again."""
        if self.point is None or not (self.max_minutes or self.max_km):
            return None
        where = f"{self.point.lat:.5f},{self.point.lon:.5f}"
        return f"v2|{where}|{self.max_minutes}|{self.max_km}|{self.mode}|{self.tolerance_pct}"  # v2: smoothed areas


class Zone(BaseModel):
    """An area to search in, or to stay out of: a drawn shape, or a named area such as "Hackney"."""

    id: str = Field(default_factory=new_id)
    label: str
    geometry: dict | None = Field(default=None, description="Leave unset; filled in from the map")
    avoid: bool = False
    point: Point | None = Field(default=None, description="Leave unset; where the area was found")
    radius_km: float | None = Field(default=None, description="Only for 'within N km of' an area; else unset")
    within: str | None = Field(
        default=None, description="Leave unset; for a part left out of a wanted place or area, that one's id"
    )


class Wish(BaseModel):
    """Something about the home itself: "balcony", "lots of light", "not ground floor"."""

    id: str = Field(default="", description="Short stable slug, e.g. 'balcony'")
    text: str
    kind: WishKind = Field(
        default="nice",
        description="must = required; nice = a plus; avoid = a deal-breaker (text names the thing to avoid)",
    )
    weight: int = Field(default=3, ge=1, le=5, description="How much it matters, 1 to 5")
    look_in: list[Literal["text", "photos"]] = Field(
        default=["text", "photos"], description="Where it can be checked: the description, the photos, or both"
    )


class Wishlist(BaseModel):
    budget: Budget = Budget()
    bedrooms: Bedrooms = Bedrooms()
    kinds: list[HomeKind] = Field(default=[], description="Empty means any kind of home")
    furnishing: Literal["furnished", "unfurnished", "any"] = "any"
    move_in_by: str | None = Field(default=None, description="ISO date the renter must be able to move in by")
    destinations: list[Destination] = []
    zones: list[Zone] = []
    wishes: list[Wish] = []
    rooms: bool = Field(default=False, description="True only for a single room in a shared home")

    def tidy(self) -> Wishlist:
        """Stable ids, no duplicates: run after the assistant or the renter changes it."""
        seen = set()
        for wish in self.wishes:
            base = wish.id or slug(wish.text)
            wish.id, number = base, 2
            while wish.id in seen:
                wish.id, number = f"{base}-{number}", number + 1
            seen.add(wish.id)
        return self

    def problems(self) -> list[Question]:
        """What still stops a hunt, worked out in code (never left to the assistant)."""
        found = []
        if not self.budget.max:
            found.append(
                Question(
                    id="budget-max",
                    field="budget.max",
                    text="What is the most you want to pay a month?",
                    why="Needed to search: portals filter by rent.",
                    kind="number",
                    blocking=True,
                )
            )
        elif self.budget.min and self.budget.min > self.budget.max:
            found.append(
                Question(
                    id="budget-min",
                    field="budget.min",
                    text=f"Your minimum (£{self.budget.min:,}) is above your maximum. What minimum did you mean?",
                    why="A minimum above the maximum matches nothing.",
                    kind="number",
                    blocking=True,
                )
            )
        if not self.destinations and not self.zones:
            found.append(
                Question(
                    id="where",
                    field="destinations.new",
                    text="Where should the home be? Name a place you want to be near, or draw an area on the map.",
                    why="Needed to search: portals are searched area by area.",
                    kind="place",
                    blocking=True,
                )
            )
        for destination in self.destinations:
            if destination.point is None:
                found.append(
                    Question(
                        id=f"place-{destination.id}",
                        field=f"destinations.{destination.id}.query",
                        text=f"Couldn't find “{destination.query}” on the map. Which place, station or postcode is it?",
                        why="Distances and travel times are measured from it.",
                        kind="place",
                        blocking=True,
                    )
                )
        for zone in self.zones:
            if zone.geometry is None:
                found.append(
                    Question(
                        id=f"zone-{zone.id}",
                        field=f"zones.{zone.id}.label",
                        text=f"Couldn't find the area “{zone.label}”. Which area did you mean, or draw it on the map?",
                        why="Homes are checked against the area's outline.",
                        kind="place",
                        blocking=True,
                    )
                )
        if self.bedrooms.min is not None and self.bedrooms.max is not None and self.bedrooms.min > self.bedrooms.max:
            found.append(
                Question(
                    id="bedrooms",
                    field="bedrooms.max",
                    text="Your minimum bedrooms is above your maximum. What maximum did you mean?",
                    why="That range matches nothing.",
                    kind="number",
                    blocking=True,
                )
            )
        return found

    def request(self) -> dict:
        """What the renter wants of the home itself, as the assistant is shown it."""
        return {
            "kinds": self.kinds or "any",
            "room_in_shared_home": self.rooms,
            "bedrooms": self.bedrooms.model_dump(),
            "furnishing": self.furnishing,
            "wishes": [{"wish_id": w.id, "text": w.text, "kind": w.kind} for w in self.wishes],
        }

    def ready(self) -> bool:
        return not any(question.blocking for question in self.problems())

    def wants_homes(self) -> bool:
        """Whole homes are wanted unless only a room was asked for. Each choice adds to the others."""
        return bool(self.kinds) or not self.rooms


class Question(BaseModel):
    """Something to ask the renter. `field` says exactly which part of the wishlist the answer fills."""

    id: str
    field: str = Field(
        description=(
            "Which part of the wishlist the answer fills: budget.max, budget.min, bedrooms.min, bedrooms.max, "
            "kinds, furnishing, move_in_by, rooms, destinations.new, destinations.<id>.max_minutes, "
            "destinations.<id>.max_km, destinations.<id>.mode, zones.new, wishes.<id>.kind, wishes.new"
        )
    )
    text: str = Field(description="The question, short and specific")
    why: str = Field(default="", description="One short line on why it matters for THIS question")
    kind: Literal["number", "choice", "multi", "place", "date", "text", "yesno"] = "text"
    options: list[str] = []
    suggested: str | None = Field(default=None, description="A sensible default answer, if there is one")
    blocking: bool = False
