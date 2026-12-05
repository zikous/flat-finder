"""New York neighbourhoods, as StreetEasy names them in its URLs ("east-village"), with a centre for each.

New York has no postcode districts to search by, so a New York search goes neighbourhood by neighbourhood.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from pydantic import BaseModel
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import shape
from shapely.prepared import prep

from places.geometry import Point

ZONE_SLACK_DEGREES = 0.005  # about 500 m, so a neighbourhood whose centre sits just outside a zone still counts
CENTRAL = ["east-village", "chelsea", "upper-west-side", "williamsburg", "park-slope", "long-island-city"]


class NycArea(BaseModel):
    slug: str  # StreetEasy's: the area every New York portal is scanned with
    name: str
    borough: str
    lat: float
    lon: float

    @property
    def point(self) -> Point:
        return Point(lat=self.lat, lon=self.lon)


@cache
def nyc_areas() -> list[NycArea]:
    rows = json.loads((Path(__file__).with_name("nyc_areas.json")).read_text())
    return [NycArea.model_validate(row) for row in rows]


def _closest_first(areas: list[NycArea], to: Point) -> list[str]:
    return [area.slug for area in sorted(areas, key=lambda area: area.point.km_to(to))]


def areas_in(zone: dict, near: Point | None = None) -> list[str]:
    """Neighbourhoods whose centre falls inside a zone (GeoJSON geometry), closest to `near` (else the zone's
    centre) first."""
    geometry = shape(zone)
    inside = prep(geometry.buffer(ZONE_SLACK_DEGREES))
    found = [area for area in nyc_areas() if inside.contains(ShapelyPoint(area.lon, area.lat))]
    centre = geometry.centroid
    return _closest_first(found, near or Point(lat=centre.y, lon=centre.x))


def areas_near(point: Point, km: float) -> list[str]:
    """Neighbourhoods whose centre is within `km` of a point; the closest first."""
    return _closest_first([area for area in nyc_areas() if area.point.km_to(point) <= km], point)
