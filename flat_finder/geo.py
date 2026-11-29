"""Turning places and addresses into coordinates, using free open data and no API keys.

  - postcodes.io (MIT licensed; ONS Postcode Directory and Ordnance Survey Open Names) for postcodes
    and outward codes such as "SW9". A full postcode is accurate to roughly a street.
  - OpenStreetMap Nominatim for place names and street addresses.

Results are cached in SQLite. We keep two failure cases apart on purpose:
  - "not_found": the service answered and has no such place -> the address can't be located.
  - "error":     the service could not be reached -> an outage, never cached.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import httpx

from .models import AreaHints
from .sources.http import PoliteClient
from .store import Store

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
POSTCODES_URL = "https://api.postcodes.io"

# Rough bounding box around Greater London: left, top, right, bottom (lon, lat).
LONDON_VIEWBOX = "-0.55,51.72,0.35,51.25"

FULL_POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
OUTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\b", re.I)


@dataclass
class GeoResult:
    status: str  # "ok", "not_found" or "error"
    lat: float | None = None
    lon: float | None = None
    precision: str = "area"  # "exact" for a full postcode, "area" otherwise


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points (haversine formula)."""
    earth_radius_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * earth_radius_km * math.asin(math.sqrt(a))


class Geocoder:
    def __init__(self, store: Store):
        self.store = store
        # Nominatim's usage policy allows at most one request per second.
        self.nominatim = PoliteClient(min_interval=1.1)
        self.postcodes = PoliteClient(min_interval=0.2)

    async def close(self) -> None:
        await self.nominatim.close()
        await self.postcodes.close()

    async def lookup(self, place: str) -> GeoResult:
        query = place.strip()
        if not query:
            return GeoResult("not_found")

        cache_key = query.lower()
        cached = self.store.geo_get(cache_key)
        if cached:
            return GeoResult(cached["status"], cached["lat"], cached["lon"], cached["precision"])

        result = await self._lookup_uncached(query)
        if result.status != "error":
            self.store.geo_put(cache_key, result.lat, result.lon, result.status, result.precision)
        return result

    async def _lookup_uncached(self, query: str) -> GeoResult:
        # 1. A full postcode in the text is the most precise thing we can get.
        full = FULL_POSTCODE.search(query)
        if full:
            result = await self._postcode(f"{full.group(1)} {full.group(2)}")
            if result.status != "not_found":
                return result

        # 2. Free text: Nominatim knows streets and place names.
        result = await self._nominatim(query)
        if result.status != "not_found":
            return result

        # 3. Last resort: an outward code such as "SW9" gives the middle of that postcode district.
        outcode = OUTCODE.search(query)
        if outcode and any(char.isdigit() for char in outcode.group(1)):
            return await self._outcode(outcode.group(1))
        return result

    async def _postcode(self, postcode: str) -> GeoResult:
        try:
            response = await self.postcodes.get(f"{POSTCODES_URL}/postcodes/{postcode.replace(' ', '')}",
                                                respect_robots=False)
            data = response.json()["result"]
            return GeoResult("ok", data["latitude"], data["longitude"], "exact")
        except Exception as error:
            return self._failure(error)

    async def _outcode(self, outcode: str) -> GeoResult:
        try:
            response = await self.postcodes.get(f"{POSTCODES_URL}/outcodes/{outcode}", respect_robots=False)
            data = response.json()["result"]
            return GeoResult("ok", data["latitude"], data["longitude"], "area")
        except Exception as error:
            return self._failure(error)

    async def _nominatim(self, query: str) -> GeoResult:
        params = {
            "q": query if "london" in query.lower() else f"{query}, London",
            "format": "jsonv2",
            "limit": 1,
            "countrycodes": "gb",
            "viewbox": LONDON_VIEWBOX,
            "bounded": 1,
        }
        try:
            response = await self.nominatim.get(
                NOMINATIM_URL + "?" + str(httpx.QueryParams(params)), respect_robots=False
            )
            matches = response.json()
        except Exception as error:
            return self._failure(error)
        if not matches:
            return GeoResult("not_found")
        return GeoResult("ok", float(matches[0]["lat"]), float(matches[0]["lon"]), "area")

    @staticmethod
    def _failure(error: Exception) -> GeoResult:
        """A 404 from postcodes.io means 'no such postcode'; anything else means the service is unavailable."""
        if "no page at" in str(error):
            return GeoResult("not_found")
        return GeoResult("error")

    async def area_hints(self, place: str, radius_km: float | None) -> AreaHints | None:
        """Work out the postcode area(s) around a place. Returns None if the place cannot be located."""
        found = await self.lookup(place)
        if found.status != "ok":
            return None

        hints = AreaHints(found.lat, found.lon)
        try:
            nearest = await self.postcodes.get(
                f"{POSTCODES_URL}/postcodes?lon={found.lon}&lat={found.lat}&limit=1", respect_robots=False)
            top = (nearest.json().get("result") or [None])[0]
            if top:
                hints.outcode = top["outcode"]
                hints.district = top.get("admin_district")
                hints.district = hints.district[0] if isinstance(hints.district, list) else hints.district
                hints.ward = top.get("admin_ward")
        except Exception:
            return hints  # coordinates are still useful without area names

        if radius_km:
            try:
                around = await self.postcodes.get(
                    f"{POSTCODES_URL}/outcodes?lon={found.lon}&lat={found.lat}"
                    f"&radius={int(min(radius_km, 25) * 1000)}&limit=10", respect_robots=False)
                hints.nearby_outcodes = [item["outcode"] for item in around.json().get("result") or []]
            except Exception:
                pass
        if hints.outcode and hints.outcode not in hints.nearby_outcodes:
            hints.nearby_outcodes.insert(0, hints.outcode)
        return hints
