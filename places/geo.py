"""Where things are in the UK, from free open data (no keys). One small class per service:

- `Postcodes`: postcodes.io. Postcodes and outcodes, reverse lookups (one or 100 at once), outcodes near a point
- `Nominatim`: OpenStreetMap's own search. A fallback for free text, and the outline of a named area ("Hackney")
- `Wards`: ONS ward boundaries (Open Government Licence), for neighbourhoods OpenStreetMap only has as a point

`Geo` is what the rest of the app talks to: it picks among them and remembers answers. It also asks Photon (komoot's
OpenStreetMap search) for free text, streets and stations, and for the suggestions in the web app.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Literal

from pydantic import BaseModel
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import shape
from shapely.ops import unary_union
from shapely.prepared import prep

from db import Database, now
from fetching import Blocked, Broken, Gone, Limit, SmartClient
from homes.listings import Listing, Place
from places.geometry import Point, Precision

UNREACHABLE = (Blocked, Broken, Gone, ValueError)  # a service that cannot answer is the same as no answer
UK_BBOX = (-8.65, 49.86, 1.77, 60.86)  # west, south, east, north
NEIGHBOURHOOD_DEGREES = 0.018  # about 1.5 km north-south (a little less east-west, fine at UK latitudes)
FULL_POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
OUTCODE = re.compile(r"^\s*([A-Z]{1,2}\d[A-Z\d]?)\s*$", re.I)
AREA_KINDS = {"district", "city", "locality", "county", "state", "suburb", "neighbourhood", "quarter", "borough"}
BATCH_WAIT_SECONDS = 0.15
PHOTON_PAUSE_SECONDS = 120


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


class Cache:
    """Answers worth keeping between runs, found by a text key. An empty answer is kept too: "nothing there"."""

    def __init__(self, db: Database):
        self.db = db

    def get(self, key: str):
        """The kept answer, or None when there is none (an answer of "nothing" comes back as {})."""
        row = self.db.one("SELECT data FROM geocache WHERE query=?", (key,))
        return json.loads(row["data"]) if row else None

    def put(self, key: str, data) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO geocache(query, data, ts) VALUES(?, ?, ?)", (key, json.dumps(data), now())
        )


class Postcodes:
    BASE = "https://api.postcodes.io"
    LIMIT = Limit("postcodes", 20, 1, 6)

    def __init__(self, http: SmartClient):
        self.http = http

    async def postcode(self, postcode: str) -> Located | None:
        data = await self._get(f"/postcodes/{postcode}")
        if not data:
            return None
        return Located(
            point=Point(lat=data["latitude"], lon=data["longitude"]),
            precision="exact",
            label=data["postcode"],
            postcode=data["postcode"],
            outcode=data.get("outcode"),
            borough=data.get("admin_district"),
        )

    async def outcode(self, outcode: str) -> Located | None:
        data = await self._get(f"/outcodes/{outcode}")
        if not data:
            return None
        district = data.get("admin_district")
        return Located(
            point=Point(lat=data["latitude"], lon=data["longitude"]),
            precision="outcode",
            label=data["outcode"],
            outcode=data["outcode"],
            borough=district[0] if isinstance(district, list) and district else None,
        )

    async def nearest(self, points: list[Point]) -> list[dict | None]:
        """The nearest postcode to each point, 100 at a time (bulk reverse lookup)."""
        answers: list[dict | None] = []
        for start in range(0, len(points), 100):
            batch = points[start : start + 100]
            body = {
                "geolocations": [{"latitude": p.lat, "longitude": p.lon, "limit": 1, "radius": 1000} for p in batch]
            }
            try:
                response = await self.http.post_json(f"{self.BASE}/postcodes", body, limit=self.LIMIT)
                results = response.json().get("result") or []
            except UNREACHABLE:
                results = [{}] * len(batch)
            answers += [(item.get("result") or [None])[0] if item else None for item in results]
        return answers

    async def outcodes_near(self, point: Point, km: float) -> list[str]:
        """Postcode districts (e.g. "SW9") whose centre is within `km` of a point; the closest first."""
        radius = int(min(max(km, 0.5), 25) * 1000)
        found = await self._get("/outcodes", {"lon": point.lon, "lat": point.lat, "radius": radius, "limit": 60})
        return [item["outcode"] for item in found or []]

    async def outcodes_in(self, zone: dict) -> list[str]:
        """Postcode districts whose centre falls inside a zone (GeoJSON geometry)."""
        geometry = shape(zone)
        centre = geometry.centroid
        corner = Point(lat=geometry.bounds[1], lon=geometry.bounds[0])
        reach = Point(lat=centre.y, lon=centre.x).km_to(corner) + 1
        params = {"lon": centre.x, "lat": centre.y, "radius": int(min(reach, 25) * 1000), "limit": 100}
        candidates = await self._get("/outcodes", params)
        inside = prep(geometry.buffer(0.01))  # about 1 km of slack, so a district on the edge still counts
        return [c["outcode"] for c in candidates or [] if inside.contains(ShapelyPoint(c["longitude"], c["latitude"]))]

    async def _get(self, path: str, params: dict | None = None):
        try:
            response = await self.http.get(self.BASE + path, params=params, cache_for=30 * 86400, limit=self.LIMIT)
            return response.json().get("result")
        except UNREACHABLE:
            return None


class Nominatim:
    URL = "https://nominatim.openstreetmap.org/search"
    LIMIT = Limit("nominatim", 1, 1.1, 1, timeout=10, attempts=2)  # its usage policy: at most one request a second

    def __init__(self, http: SmartClient, cache: Cache):
        self.http = http
        self.cache = cache

    async def point(self, query: str) -> Point | None:
        params = {"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "gb"}
        matches = await self._get(params)
        return Point(lat=float(matches[0]["lat"]), lon=float(matches[0]["lon"])) if matches else None

    async def outline(self, name: str) -> dict | None:
        """The boundary of a named area ("Hackney", "Didsbury", "Leeds") as GeoJSON."""
        key = "outline:" + name.strip().lower()
        if (kept := self.cache.get(key)) is not None:
            return kept or None
        params = {
            "q": name,
            "format": "jsonv2",
            "countrycodes": "gb",
            "polygon_geojson": 1,
            "polygon_threshold": 0.0005,  # simplified to about 50 m: plenty for "is this home inside?"
            "limit": 5,
        }
        matches = await self._get(params)
        if matches is None:
            return None  # the service failed: not worth remembering as "no outline"
        # Only real areas: a building or a park that happens to share the name is not "the area".
        outline = next(
            (
                match["geojson"]
                for match in matches
                if match.get("class") in ("boundary", "place")
                and match.get("geojson", {}).get("type") in ("Polygon", "MultiPolygon")
            ),
            None,
        )
        self.cache.put(key, outline or {})
        return outline

    async def _get(self, params: dict) -> list | None:
        try:
            response = await self.http.get(self.URL, params=params, cache_for=30 * 86400, limit=self.LIMIT)
            return response.json()
        except UNREACHABLE:
            return None


class Wards:
    URL = (
        "https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
        "Wards_December_2024_Boundaries_UK_BGC/FeatureServer/0/query"
    )
    LIMIT = Limit("ons", 5, 1, 2, timeout=10, attempts=2)
    NAMESAKE_DEGREES = 0.05  # about 5 km: wards further than this from the place are namesakes

    def __init__(self, http: SmartClient, cache: Cache):
        self.http = http
        self.cache = cache

    async def shape(self, name: str, near: Point) -> dict | None:
        """The electoral wards named after the area and close to it (Pimlico = Pimlico North + Pimlico South);
        else the ward at the point itself."""
        key = f"wards:{name.lower()}:{near.lat:.3f},{near.lon:.3f}"
        if (kept := self.cache.get(key)) is not None:
            return kept or None

        common = {"outFields": "WD24NM", "outSR": 4326, "f": "geojson", "geometryPrecision": 5}
        quoted = name.upper().replace("'", "''")
        by_name = {**common, "where": f"UPPER(WD24NM) LIKE '%{quoted}%'"}
        at_point = {
            **common,
            "where": "1=1",
            "geometry": f"{near.lon},{near.lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
        }
        found = None
        for params in (by_name, at_point):
            if wards := await self._near(params, near):
                found = unary_union(wards).__geo_interface__
                break
        self.cache.put(key, found or {})
        return found

    async def _near(self, params: dict, near: Point) -> list:
        try:
            response = await self.http.get(self.URL, params=params, cache_for=90 * 86400, limit=self.LIMIT)
            features = response.json().get("features") or []
        except UNREACHABLE:
            return []
        spot = ShapelyPoint(near.lon, near.lat)
        shapes = [shape(feature["geometry"]) for feature in features if feature.get("geometry")]
        return [s for s in shapes if s.distance(spot) < self.NAMESAKE_DEGREES]


class Geo:
    """Where a place is, which postcode districts cover an area, and what an area looks like."""

    PHOTON = "https://photon.komoot.io/api/"
    PHOTON_LIMIT = Limit("photon", 2, 1, 2, timeout=6, attempts=1)

    def __init__(self, http: SmartClient, db: Database):
        cache = Cache(db)
        self.http = http
        self.cache = cache
        self._photon_down_until = 0.0
        self.postcodes = Postcodes(http)
        self.nominatim = Nominatim(http, cache)
        self.wards = Wards(http, cache)

    async def locate(self, query: str) -> Located | None:
        """Where a place, street, station or postcode is. None if it cannot be found in the UK."""
        query = query.strip()
        if not query:
            return None
        key = "locate:" + query.lower()
        if (kept := self.cache.get(key)) is not None:
            return Located.model_validate(kept) if kept else None
        found = await self._locate(query)
        self.cache.put(key, found.model_dump() if found else {})
        return found

    async def suggest(self, query: str, limit: int = 6) -> list[Suggestion]:
        """Places in the UK matching what the renter is typing."""
        if len(query.strip()) < 2 or time.monotonic() < self._photon_down_until:
            return []
        params = {"q": query, "limit": limit, "lang": "en", "bbox": ",".join(map(str, UK_BBOX))}
        try:
            response = await self.http.get(self.PHOTON, params=params, cache_for=7 * 86400, limit=self.PHOTON_LIMIT)
            features = response.json().get("features") or []
        except UNREACHABLE:
            self._photon_down_until = time.monotonic() + PHOTON_PAUSE_SECONDS  # it is down: don't wait on it again soon
            return []
        return [self._suggestion(feature) for feature in features]

    async def area(self, name: str) -> dict | None:
        """The real shape of a named area: its OpenStreetMap boundary (boroughs, towns), else the wards named after
        it near where it is, else the ward it sits in. A circle is only the last resort."""
        if outline := await self.nominatim.outline(name):
            return outline
        found = await self.locate(name)
        if found is None:
            return None
        if wards := await self.wards.shape(name.split(",")[0].strip(), found.point):
            return wards
        return ShapelyPoint(found.point.lon, found.point.lat).buffer(NEIGHBOURHOOD_DEGREES).__geo_interface__

    async def nearest_postcodes(self, points: list[Point]) -> list[dict | None]:
        return await self.postcodes.nearest(points)

    async def outcodes_near(self, point: Point, km: float) -> list[str]:
        return await self.postcodes.outcodes_near(point, km)

    async def outcodes_in(self, zone: dict) -> list[str]:
        return await self.postcodes.outcodes_in(zone)

    async def _locate(self, query: str) -> Located | None:
        if match := FULL_POSTCODE.search(query):
            if found := await self.postcodes.postcode("".join(match.groups())):
                return found
        if match := OUTCODE.match(query):
            if found := await self.postcodes.outcode(match.group(1)):
                return found
        if suggestions := await self.suggest(query, limit=1):
            best = suggestions[0]
            return await self._with_postcode_area(Located(point=best.point, precision="street", label=best.label))
        if point := await self.nominatim.point(query):
            return await self._with_postcode_area(Located(point=point, precision="area", label=query))
        return None

    @staticmethod
    def _suggestion(feature: dict) -> Suggestion:
        props = feature.get("properties") or {}
        lon, lat = feature["geometry"]["coordinates"]
        detail = ", ".join(part for part in (props.get("street"), props.get("district"), props.get("postcode")) if part)
        is_area = props.get("type") in AREA_KINDS or props.get("osm_value") in AREA_KINDS
        return Suggestion(
            label=props.get("name") or props.get("street") or detail,
            detail=detail,
            point=Point(lat=lat, lon=lon),
            kind="area" if is_area else "place",
        )

    async def _with_postcode_area(self, found: Located) -> Located:
        [nearest] = await self.postcodes.nearest([found.point])
        if nearest:
            found.outcode, found.borough = nearest.get("outcode"), nearest.get("admin_district")
        return found


# --- Placing listings in bulk ---


class PositionBatcher:
    """Places listings in batches: requests arriving within 150 ms share one postcodes.io bulk call."""

    def __init__(self, geo: Geo):
        self.geo = geo
        self._waiting: list[tuple[Listing, asyncio.Future]] = []
        self._timer: asyncio.TimerHandle | None = None

    async def place(self, listing: Listing) -> Place:
        if listing.place.point is None:
            if listing.place.outcode:
                found = await self.geo.locate(listing.place.outcode)
                if found:
                    return Place(point=found.point, precision="outcode", outcode=found.outcode, district=found.borough)
            return Place()
        future = asyncio.get_running_loop().create_future()
        self._waiting.append((listing, future))
        if self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(BATCH_WAIT_SECONDS, self._send)
        return await future

    def _send(self) -> None:
        batch, self._waiting, self._timer = self._waiting[:100], self._waiting[100:], None
        if self._waiting:
            self._timer = asyncio.get_running_loop().call_later(BATCH_WAIT_SECONDS, self._send)
        asyncio.ensure_future(self._resolve(batch))

    async def _resolve(self, batch: list[tuple[Listing, asyncio.Future]]) -> None:
        points = [point for listing, _ in batch if (point := listing.place.point)]
        try:
            nearest = await self.geo.nearest_postcodes(points)
        except Exception:
            nearest = [None] * len(batch)
        for index, (listing, future) in enumerate(batch):
            info = nearest[index] if index < len(nearest) else None
            place = listing.place.model_copy()
            if info:
                place.postcode, place.outcode, place.district = (
                    info.get("postcode"),
                    info.get("outcode"),
                    info.get("admin_district"),
                )
            if not future.done():
                future.set_result(place)
