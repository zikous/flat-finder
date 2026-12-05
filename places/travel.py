"""How long it takes to get from a home to a place that matters (work, school...).

Transitous (https://transitous.org) is a free, community-run journey planner built on open timetables; it
covers public transport across the UK, Europe and North America (New York included) and also plans bike rides.
No key is needed. Journeys are planned to arrive at 08:45 local time on the next weekday, cached per ~150 m of
origin, and replaced by an estimate (marked as such) when the planner has no answer. Walking is always estimated.
"""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from shapely.geometry import MultiPolygon, mapping
from shapely.geometry import Point as Spot
from shapely.ops import transform, unary_union

from places.cities import city_at
from places.geometry import Point
from utils.http_client import Blocked, Broken, Gone, Limit, SmartClient

TRANSIT_LIMIT = Limit("transit", 2, 1, 2)  # a free community service: keep it gentle
PLANNER = "https://api.transitous.org/api/v5/plan"
REACHABLE = "https://api.transitous.org/api/v1/one-to-all"
WALK_KMH = 4.5
LAST_WALK_MAX_KM = 1.2  # nobody walks further than this from the station to the door
Mode = Literal["transit", "cycle", "walk"]

# Door-to-door speed (km/h) and minutes of overhead, for estimates.
ESTIMATE = {"transit": (17.0, 10), "cycle": (14.0, 3), "walk": (4.8, 0)}
STREET_DETOUR = 1.3  # streets are not straight lines


class Trip(BaseModel):
    minutes: int
    mode: Mode
    estimated: bool = False
    summary: str = ""  # e.g. "Victoria line"


def _rounded(point: Point) -> str:
    """About 150 m of precision, so nearby homes share one planned journey."""
    return f"{round(point.lat * 700) / 700:.4f},{round(point.lon * 450) / 450:.4f}"


def _next_weekday_morning(near: Point) -> str:
    """08:45 on the next weekday, local time where the journey is."""
    zone = ZoneInfo(city_at(near).timezone)
    day = datetime.now(zone).date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, time(8, 45), tzinfo=zone).isoformat()


class Travel:
    def __init__(self, http: SmartClient):
        self.http = http

    async def trip(self, origin: Point, destination: Point, mode: Mode = "transit") -> Trip:
        if mode == "walk":
            return self.estimate(origin, destination, mode)

        params = {"fromPlace": _rounded(origin), "toPlace": _rounded(destination)}
        if mode == "transit":
            params |= {"time": _next_weekday_morning(destination), "arriveBy": "true"}
        else:
            params |= {"directModes": "BIKE", "transitModes": ""}
        try:
            response = await self.http.get(PLANNER, params=params, cache_for=14 * 86400, limit=TRANSIT_LIMIT)
            plan = response.json()
        except (Blocked, Broken, Gone, ValueError):
            return self.estimate(origin, destination, mode)

        options = (plan.get("itineraries") or []) + (plan.get("direct") or [])
        if not options:
            return self.estimate(origin, destination, mode)
        best = min(options, key=lambda option: option.get("duration", 10**9))
        lines = [leg.get("routeShortName") or leg.get("mode", "").title() for leg in best.get("legs") or []]
        lines = [line for line in dict.fromkeys(lines) if line and line not in ("Walk", "Bike")]
        return Trip(minutes=round(best["duration"] / 60), mode=mode, summary=", ".join(lines))

    @staticmethod
    def estimate(origin: Point, destination: Point, mode: Mode) -> Trip:
        speed, overhead = ESTIMATE[mode]
        km = origin.km_to(destination) * STREET_DETOUR
        return Trip(minutes=round(km / speed * 60 + overhead), mode=mode, estimated=True)

    async def reach(self, destination: Point, minutes: float, mode: Mode = "transit") -> dict | None:
        """The real area from which `destination` can be reached in `minutes` (GeoJSON), or None if unknown.

        For public transport: every stop the journey planner says reaches the destination by 08:45 in time, plus
        the walk left from each stop (and the walk straight to the door). For cycling and walking, a circle at
        their steady speed. Distances are worked out on a flat km grid around the destination.
        """
        if mode != "transit":
            speed, overhead = ESTIMATE[mode]
            km = max(0.5, (minutes - overhead) / 60 * speed / STREET_DETOUR)
            return _to_geojson([Spot(0, 0).buffer(km, 48)], destination)

        params = {
            "one": f"{destination.lat},{destination.lon}",
            "maxTravelTime": math.ceil(minutes),
            "time": _next_weekday_morning(destination),
            "arriveBy": "true",
        }
        try:
            response = await self.http.get(REACHABLE, params=params, cache_for=14 * 86400, limit=TRANSIT_LIMIT)
            stops = response.json().get("all") or []
        except (Blocked, Broken, Gone, ValueError):
            return None
        if not stops:
            return None

        lat_km, lon_km = 111.32, 111.32 * math.cos(math.radians(destination.lat))
        circles = [Spot(0, 0).buffer(min(minutes / 60 * WALK_KMH, LAST_WALK_MAX_KM * 1.5), 32)]
        for stop in stops:
            left = minutes - stop.get("duration", minutes)
            if left <= 0:
                continue
            place = stop["place"]
            x, y = (place["lon"] - destination.lon) * lon_km, (place["lat"] - destination.lat) * lat_km
            circles.append(Spot(x, y).buffer(min(left / 60 * WALK_KMH, LAST_WALK_MAX_KM), 16))
        return _to_geojson(circles, destination)


def circle(centre: Point, km: float) -> dict:
    """A circle of `km` around a point, as GeoJSON."""
    return _to_geojson([Spot(0, 0).buffer(km, 48)], centre)


def _to_geojson(shapes_km: list, centre: Point) -> dict:
    """Merge shapes drawn in km around `centre`, simplify them, and turn them back into longitude/latitude."""
    lat_km, lon_km = 111.32, 111.32 * math.cos(math.radians(centre.lat))
    # Close small gaps between neighbouring stops (grow then shrink by 300 m), drop crumbs, smooth the outline.
    merged = unary_union(shapes_km).buffer(0.3).buffer(-0.3)
    if isinstance(merged, MultiPolygon):
        merged = unary_union([part for part in merged.geoms if part.area > 0.05])
    merged = merged.simplify(0.08)
    lonlat = transform(lambda x, y, z=None: (centre.lon + x / lon_km, centre.lat + y / lat_km), merged)
    return mapping(lonlat)
