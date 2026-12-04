"""How long it takes to get from a home to a place that matters (work, school...).

`Travel` is what the app needs from a journey planner; a country picks one (see core/countries). Planners can fail or
not know a route, so every planner falls back on `Travel.estimate`, a door-to-door guess that is marked as one.
Walking is always estimated: it is predictable.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel
from shapely.geometry import Point as Spot
from shapely.geometry import mapping
from shapely.ops import transform, unary_union

from core.places.geo import Point

WALK_KMH = 4.5
Mode = Literal["transit", "cycle", "walk"]

# Door-to-door speed (km/h) and minutes of overhead, for estimates.
ESTIMATE = {"transit": (17.0, 10), "cycle": (14.0, 3), "walk": (4.8, 0)}
STREET_DETOUR = 1.3  # streets are not straight lines


class Trip(BaseModel):
    minutes: int
    mode: Mode
    estimated: bool = False
    summary: str = ""  # e.g. "Victoria line"


class Travel(ABC):
    @abstractmethod
    async def trip(self, origin: Point, destination: Point, mode: Mode = "transit") -> Trip:
        """The journey from a home to a destination, at the morning rush."""

    @abstractmethod
    async def reach(self, destination: Point, minutes: float, mode: Mode = "transit") -> dict | None:
        """The area (GeoJSON) from which `destination` can be reached in `minutes`, or None if unknown."""

    @staticmethod
    def estimate(origin: Point, destination: Point, mode: Mode) -> Trip:
        speed, overhead = ESTIMATE[mode]
        km = origin.km_to(destination) * STREET_DETOUR
        return Trip(minutes=round(km / speed * 60 + overhead), mode=mode, estimated=True)


def circle(centre: Point, km: float) -> dict:
    """A circle of `km` around a point, as GeoJSON."""
    return _to_geojson([Spot(0, 0).buffer(km, 48)], centre)


def _to_geojson(shapes_km: list, centre: Point) -> dict:
    """Merge shapes drawn in km around `centre`, simplify them, and turn them back into longitude/latitude."""
    lat_km, lon_km = 111.32, 111.32 * math.cos(math.radians(centre.lat))
    # Close small gaps between neighbouring stops (grow then shrink by 300 m), drop crumbs, smooth the outline.
    merged = unary_union(shapes_km).buffer(0.3).buffer(-0.3)
    if merged.geom_type == "MultiPolygon":
        merged = unary_union([part for part in merged.geoms if part.area > 0.05])
    merged = merged.simplify(0.08)
    lonlat = transform(lambda x, y, z=None: (centre.lon + x / lon_km, centre.lat + y / lat_km), merged)
    return mapping(lonlat)


def steady_reach(destination: Point, minutes: float, mode: Mode) -> dict:
    """For cycling and walking, a circle at their steady speed."""
    speed, overhead = ESTIMATE[mode]
    km = max(0.5, (minutes - overhead) / 60 * speed / STREET_DETOUR)
    return _to_geojson([Spot(0, 0).buffer(km, 48)], destination)
