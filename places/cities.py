"""The cities a search can be in, and what differs between them: money, the map, and how places are looked up.

London keeps every UK-only service (postcodes.io for postcodes and postcode districts, ONS wards for
neighbourhoods). Elsewhere only OpenStreetMap services are used, kept to the city's own box on the map.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from places.geometry import Point

CityName = Literal["london", "nyc"]


class City(BaseModel):
    name: CityName
    label: str
    currency: str  # symbol shown before amounts
    bbox: tuple[float, float, float, float]  # west, south, east, north: place lookups stay inside it
    country: str  # ISO code for Nominatim's countrycodes
    centre: Point
    uk: bool  # postcodes.io and ONS wards apply
    timezone: str  # journeys are planned to arrive at 08:45 local time

    def contains(self, point: Point) -> bool:
        west, south, east, north = self.bbox
        return west <= point.lon <= east and south <= point.lat <= north

    def money(self, amount: float) -> str:
        return f"{self.currency}{round(amount):,}"


CITIES: dict[str, City] = {
    "london": City(
        name="london",
        label="London",
        currency="£",
        bbox=(-8.65, 49.86, 1.77, 60.86),  # the whole UK, as before: the app has always searched UK-wide
        country="gb",
        centre=Point(lat=51.507, lon=-0.128),
        uk=True,
        timezone="Europe/London",
    ),
    "nyc": City(
        name="nyc",
        label="New York",
        currency="$",
        bbox=(-74.30, 40.45, -73.65, 40.95),  # the five boroughs and the edge of New Jersey across the Hudson
        country="us",
        centre=Point(lat=40.735, lon=-73.990),
        uk=False,
        timezone="America/New_York",
    ),
}
LONDON = CITIES["london"]


def city(name: str | None) -> City:
    return CITIES.get(name or "london", LONDON)


def city_at(point: Point) -> City:
    """The city a point is in; London (the UK) when it is in none of the others."""
    return next((c for c in CITIES.values() if not c.uk and c.contains(point)), LONDON)
