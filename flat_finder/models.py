"""Shared data shapes."""
from __future__ import annotations

from dataclasses import dataclass, field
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
    strict_distance: bool = Field(default=False, description="Reject listings whose exact position is unknown when a distance limit is set")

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


class Listing(BaseModel):
    """A normalized portal listing."""

    portal: str
    source_id: str
    url: str
    title: str = ""
    address: str = ""
    area: str = ""
    price_pcm: int | None = None
    bedrooms: int | None = None
    property_type: str | None = None
    furnishing: str | None = None
    available: str | None = None
    description: str = ""
    features: list[str] = []
    photos: list[str] = []
    lat: float | None = None
    lon: float | None = None
    added: str | None = None  # ISO datetime the portal says it was listed
    is_room: bool = False

    @property
    def key(self) -> str:
        return f"{self.portal}:{self.source_id}"


class Evidence(BaseModel):
    preference: str
    status: Literal["met", "unmet", "unknown"]
    quote: str = ""


class Qualitative(BaseModel):
    """Bounded Claude analysis of listing text."""

    evidence: list[Evidence] = []
    risks: list[str] = []
    deal_breakers_hit: list[str] = []
    must_haves_missing: list[str] = []


class Verdict(BaseModel):
    verdict: Literal["match", "maybe", "reject"]
    score: float
    breakdown: dict[str, float] = {}
    reasons: list[str] = []
    headline: str = ""
    risks: list[str] = []
    evidence: list[Evidence] = []
    distance_km: float | None = None
    location_status: Literal["ok", "unlocatable", "geocoder_down", "unset"] = "unset"


@dataclass
class AreaHints:
    """Names a portal will understand for the place the renter asked about.

    Renters often give a street address ("9 Bressenden Place, SW1E 5BY"), but portals only
    have pages for areas, so we work out the postcode area (outcode) and its neighbours.
    """

    lat: float
    lon: float
    outcode: str | None = None
    district: str | None = None
    ward: str | None = None
    nearby_outcodes: list[str] = field(default_factory=list)  # nearest first, includes `outcode`
