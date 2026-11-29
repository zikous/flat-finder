"""A portal listing, what the assistant found in its text, and how it was judged."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel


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
