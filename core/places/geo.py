"""Where things are: the shapes every country's map service answers in, and what one has to be able to do.

A country (see core/countries) supplies a `Geo` built on whatever free open data it has. Everything else in the app
talks only to this interface. A "search area" is whatever unit that country's property portals are searched by
(a postcode district in the UK).
"""

from __future__ import annotations

import json
import math
from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import shape
from shapely.prepared import prep

from infra.db import Database, now

Precision = Literal["exact", "street", "outcode", "area", "unknown"]


class Point(BaseModel):
    lat: float
    lon: float

    def km_to(self, other: Point) -> float:
        """Great-circle distance (haversine)."""
        phi1, phi2 = math.radians(self.lat), math.radians(other.lat)
        d_phi = phi2 - phi1
        d_lambda = math.radians(other.lon - self.lon)
        a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
        return 2 * 6371.0 * math.asin(math.sqrt(a))


class Located(BaseModel):
    """The answer to "where is this?"."""

    point: Point
    precision: Precision
    label: str = ""
    postcode: str | None = None
    outcode: str | None = None
    borough: str | None = None


class Suggestion(BaseModel):
    label: str
    detail: str = ""
    point: Point
    kind: Literal["place", "area"] = "place"  # a station or a street is a place; a neighbourhood is an area


class Address(BaseModel):
    """The postal details of a spot, as far as the country has them."""

    postcode: str | None = None
    outcode: str | None = None  # the search area it belongs to
    district: str | None = None  # local authority, e.g. "Hackney" or "Manchester"


class Geo(ABC):
    """Finding places, outlines and search areas. Answers are cached in the database by the implementation."""

    def __init__(self, db: Database):
        self.db = db

    @abstractmethod
    async def locate(self, query: str) -> Located | None:
        """Where a place, street, station or postcode is. None if it cannot be found in the country."""

    @abstractmethod
    async def suggest(self, query: str, limit: int = 6) -> list[Suggestion]:
        """Places matching what the renter is typing."""

    @abstractmethod
    async def area(self, name: str) -> dict | None:
        """The real shape (GeoJSON) of a named area; a circle only as a last resort. None if it is unknown."""

    @abstractmethod
    async def addresses(self, points: list[Point]) -> list[Address | None]:
        """The postal details at each point, many at once. None where nothing is known."""

    @abstractmethod
    async def search_areas_near(self, point: Point, km: float) -> list[str]:
        """The search areas within `km` of a point, closest first."""

    @abstractmethod
    async def search_areas_in(self, zone: dict) -> list[str]:
        """The search areas that fall inside a zone (GeoJSON geometry)."""

    def _cached(self, key: str):
        row = self.db.one("SELECT data FROM geocache WHERE query=?", (key,))
        return json.loads(row["data"]) if row else None

    def _remember(self, key: str, data) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO geocache(query, data, ts) VALUES(?, ?, ?)", (key, json.dumps(data), now())
        )


class Zones:
    """Fast point-in-zone checks for a list of include / avoid zones."""

    def __init__(self, include: list[dict], avoid: list[dict]):
        self._include = [prep(shape(geometry)) for geometry in include]
        self._avoid = [prep(shape(geometry)) for geometry in avoid]

    def inside_included(self, point: Point) -> bool:
        spot = ShapelyPoint(point.lon, point.lat)
        return not self._include or any(zone.contains(spot) for zone in self._include)

    def inside_avoided(self, point: Point) -> bool:
        spot = ShapelyPoint(point.lon, point.lat)
        return any(zone.contains(spot) for zone in self._avoid)
