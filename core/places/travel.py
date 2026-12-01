"""How long it takes to get from a home to a place that matters (work, school...).

Transitous (https://transitous.org) is a free, community-run journey planner built on open timetables; it
covers public transport across the UK and Europe and also plans bike rides. No key is needed. Journeys are
planned to arrive at 08:45 on the next weekday, cached per ~150 m of origin, and replaced by an estimate
(marked as such) when the planner has no answer. Walking is always estimated: it is predictable.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Literal

from pydantic import BaseModel

from core.places.geo import Point
from infra.http import Blocked, Broken, Gone, SmartClient

PLANNER = "https://api.transitous.org/api/v5/plan"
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


def _next_weekday_morning() -> str:
    day = datetime.now().date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, time(8, 45)).astimezone().isoformat()


class Travel:
    def __init__(self, http: SmartClient):
        self.http = http

    async def trip(self, origin: Point, destination: Point, mode: Mode = "transit") -> Trip:
        if mode == "walk":
            return self.estimate(origin, destination, mode)

        params = {"fromPlace": _rounded(origin), "toPlace": _rounded(destination)}
        if mode == "transit":
            params |= {"time": _next_weekday_morning(), "arriveBy": "true"}
        else:
            params |= {"directModes": "BIKE", "transitModes": ""}
        try:
            response = await self.http.get(PLANNER, params=params, cache_for=14 * 86400, limit="transit")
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
