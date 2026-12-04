"""Journey times from Transitous (https://transitous.org), a free, community-run journey planner built on open
timetables. It covers public transport across Europe (the UK included) and also plans bike rides. No key is needed.

Journeys are planned to arrive at 08:45 on the next weekday, cached per ~150 m of origin, and replaced by an
estimate (marked as such) when the planner has no answer.
"""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from shapely.geometry import Point as Spot

from core.places.geo import Point
from core.places.travel import WALK_KMH, Mode, Travel, Trip, _to_geojson, steady_reach
from infra.http import Blocked, Broken, Gone, SmartClient

HEADERS = {"User-Agent": "FlatFinder/0.1 (+https://github.com/zikous/flat-finder)"}
PLANNER = "https://api.transitous.org/api/v5/plan"
REACHABLE = "https://api.transitous.org/api/v1/one-to-all"
LAST_WALK_MAX_KM = 1.2  # nobody walks further than this from the station to the door


def _rounded(point: Point) -> str:
    """About 150 m of precision, so nearby homes share one planned journey."""
    return f"{round(point.lat * 700) / 700:.4f},{round(point.lon * 450) / 450:.4f}"


def _next_weekday_morning(zone: ZoneInfo | None = None) -> str:
    day = datetime.now(zone).date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, time(8, 45), tzinfo=zone).astimezone().isoformat()


class Transitous(Travel):
    def __init__(self, http: SmartClient, timezone: str | None = None):
        self.zone = ZoneInfo(timezone) if timezone else None
        self.http = http

    async def trip(self, origin: Point, destination: Point, mode: Mode = "transit") -> Trip:
        if mode == "walk":
            return self.estimate(origin, destination, mode)

        params = {"fromPlace": _rounded(origin), "toPlace": _rounded(destination)}
        if mode == "transit":
            params |= {"time": _next_weekday_morning(self.zone), "arriveBy": "true"}
        else:
            params |= {"directModes": "BIKE", "transitModes": ""}
        try:
            response = await self.http.get(
                PLANNER, params=params, cache_for=14 * 86400, limit="transit", headers=HEADERS
            )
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

    async def reach(self, destination: Point, minutes: float, mode: Mode = "transit") -> dict | None:
        """The real area from which `destination` can be reached in `minutes` (GeoJSON), or None if unknown.

        For public transport: every stop the journey planner says reaches the destination by 08:45 in time, plus
        the walk left from each stop (and the walk straight to the door). For cycling and walking, a circle at
        their steady speed. Distances are worked out on a flat km grid around the destination.
        """
        if mode != "transit":
            return steady_reach(destination, minutes, mode)

        params = {
            "one": f"{destination.lat},{destination.lon}",
            "maxTravelTime": math.ceil(minutes),
            "time": _next_weekday_morning(self.zone),
            "arriveBy": "true",
        }
        try:
            response = await self.http.get(
                REACHABLE, params=params, cache_for=14 * 86400, limit="transit", headers=HEADERS
            )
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
