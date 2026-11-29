"""What the renter wants, and what the assistant understood from a brief."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Strength = Literal["must", "nice"]
PropertyType = Literal["flat", "house", "studio", "room", "any"]
Furnishing = Literal["furnished", "unfurnished", "either"]


class Preference(BaseModel):
    """A qualitative wish about a flat (balcony, quiet street, ...)."""

    text: str
    strength: Strength = "nice"
    weight: int = Field(default=3, ge=1, le=5)


class Criteria(BaseModel):
    """Structured renter criteria. Unspecified values stay unset."""

    max_rent: int | None = Field(default=None, description="Max monthly rent in GBP")
    min_rent: int | None = None
    min_bedrooms: int | None = None
    max_bedrooms: int | None = None
    property_type: PropertyType = "any"
    furnishing: Furnishing = "either"
    available_from: str | None = Field(default=None, description="ISO date, earliest move-in")
    available_by: str | None = Field(default=None, description="ISO date, latest move-in")
    location: str | None = Field(default=None, description="Place name, or 'London' for all London")
    all_london: bool = False
    max_distance_km: float | None = Field(default=None, description="Distance from location in km")
    excluded_areas: list[str] = []
    must_haves: list[str] = []
    deal_breakers: list[str] = []
    preferences: list[Preference] = []
    lifestyle_notes: str | None = None
    room_search: bool = False
    strict_distance: bool = Field(
        default=False, description="Reject listings whose exact position is unknown when a distance limit is set"
    )

    def has_location_scope(self) -> bool:
        return self.all_london or bool(self.location)


class Issue(BaseModel):
    field: str
    kind: Literal["missing", "ambiguous", "contradiction"] = "missing"
    question: str
    blocking: bool = False


class Understanding(BaseModel):
    """What Claude extracted from a brief."""

    criteria: Criteria
    issues: list[Issue] = []
    summary: str = ""
