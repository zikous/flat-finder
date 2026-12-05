"""Coordinates, location precision, and containment in search zones."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import shape
from shapely.prepared import prep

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
