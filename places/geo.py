"""Where things are, from free open data (no keys). Every lookup stays inside the search's city.

- postcodes.io: postcodes and outcodes, reverse lookups (one at a time or 100 at once), outcodes near a point
- Photon (komoot, OpenStreetMap): free text, streets and stations; also the place suggestions in the web app
- Nominatim (OpenStreetMap): fallback for free text, and the outline of a named area ("Hackney", "Leeds")
- ONS ward boundaries (Open Government Licence): neighbourhoods OpenStreetMap only has as a point ("Pimlico")

postcodes.io and the ONS wards are UK-only, so they are used only for a UK city.
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import shape
from shapely.ops import unary_union
from shapely.prepared import prep

from fetching.client import Blocked, Broken, Gone, Limit, SmartClient
from places.cities import LONDON, City
from places.geometry import Point, Precision
from storage.database import Database, now

POSTCODES = "https://api.postcodes.io"
POSTCODES_LIMIT = Limit("postcodes", 20, 1, 6)
PHOTON = "https://photon.komoot.io/api/"
PHOTON_LIMIT = Limit("photon", 2, 1, 2)
NOMINATIM = "https://nominatim.openstreetmap.org/search"
NOMINATIM_LIMIT = Limit("nominatim", 1, 1.1, 1)  # its usage policy: at most one request a second
ONS_LIMIT = Limit("ons", 5, 1, 2)
ONS_WARDS = (
    "https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
    "Wards_December_2024_Boundaries_UK_BGC/FeatureServer/0/query"
)
WARD_SEARCH_DEGREES = 0.05  # about 5 km: wards further than this from the place are namesakes
NEIGHBOURHOOD_DEGREES = 0.018  # about 1.5 km north-south (a little less east-west, fine at UK latitudes)


def _key(kind: str, query: str, city: City) -> str:
    """Cache key; London keeps the keys it had before there were other cities."""
    return f"{kind}:{query}" if city is LONDON else f"{kind}:{city.name}:{query}"


FULL_POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
OUTCODE = re.compile(r"^\s*([A-Z]{1,2}\d[A-Z\d]?)\s*$", re.I)


class Located(BaseModel):
    """The answer to "where is this?"."""

    point: Point
    precision: Precision
    label: str = ""
    postcode: str | None = None
    outcode: str | None = None
    borough: str | None = None


AREA_KINDS = {"district", "city", "locality", "county", "state", "suburb", "neighbourhood", "quarter", "borough"}


class Suggestion(BaseModel):
    label: str
    detail: str = ""
    point: Point
    kind: Literal["place", "area"] = "place"  # a station or a street is a place; a neighbourhood is an area


class Geo:
    def __init__(self, http: SmartClient, db: Database):
        self.http = http
        self.db = db

    async def locate(self, query: str, city: City = LONDON) -> Located | None:
        """Where a place, street, station or postcode is. None if it cannot be found in the city."""
        query = query.strip()
        if not query:
            return None
        cache_key = _key("locate", query.lower(), city)
        cached = self._cached(cache_key)
        if cached is not None:
            return Located.model_validate(cached) if cached else None

        found = await self._locate_uncached(query, city)
        self._remember(cache_key, found.model_dump() if found else {})
        return found

    async def _locate_uncached(self, query: str, city: City) -> Located | None:
        if city.uk:
            postcode = FULL_POSTCODE.search(query)
            if postcode:
                found = await self._postcode("".join(postcode.groups()))
                if found:
                    return found
            outcode = OUTCODE.match(query)
            if outcode:
                found = await self._outcode(outcode.group(1))
                if found:
                    return found
        suggestions = await self.suggest(query, limit=1, city=city)
        if suggestions:
            best = suggestions[0]
            found = Located(point=best.point, precision="street", label=best.label)
            return await self._with_postcode_area(found) if city.uk else found
        return await self._nominatim(query, city)

    async def suggest(self, query: str, limit: int = 6, city: City = LONDON) -> list[Suggestion]:
        """Places in the city matching what the renter is typing (Photon)."""
        if len(query.strip()) < 2:
            return []
        params = {"q": query, "limit": limit, "lang": "en", "bbox": ",".join(map(str, city.bbox))}
        try:
            response = await self.http.get(PHOTON, params=params, cache_for=7 * 86400, limit=PHOTON_LIMIT)
            features = response.json().get("features") or []
        except (Blocked, Broken, Gone, ValueError):
            return []
        suggestions = []
        for feature in features:
            props = feature.get("properties") or {}
            lon, lat = feature["geometry"]["coordinates"]
            name = props.get("name") or props.get("street") or ""
            detail = ", ".join(
                part for part in (props.get("street"), props.get("district"), props.get("postcode")) if part
            )
            is_area = props.get("type") in AREA_KINDS or props.get("osm_value") in AREA_KINDS
            suggestions.append(
                Suggestion(
                    label=name or detail,
                    detail=detail,
                    point=Point(lat=lat, lon=lon),
                    kind="area" if is_area else "place",
                )
            )
        return suggestions

    async def _nominatim(self, query: str, city: City) -> Located | None:
        params = {"q": query, "format": "jsonv2", "limit": 1, "countrycodes": city.country, **_inside(city)}
        try:
            response = await self.http.get(NOMINATIM, params=params, cache_for=30 * 86400, limit=NOMINATIM_LIMIT)
            matches = response.json()
        except (Blocked, Broken, Gone, ValueError):
            return None
        if not matches:
            return None
        point = Point(lat=float(matches[0]["lat"]), lon=float(matches[0]["lon"]))
        found = Located(point=point, precision="area", label=query)
        return await self._with_postcode_area(found) if city.uk else found

    async def _postcode(self, postcode: str) -> Located | None:
        data = await self._postcodes_get(f"/postcodes/{postcode}")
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

    async def _outcode(self, outcode: str) -> Located | None:
        data = await self._postcodes_get(f"/outcodes/{outcode}")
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

    async def _with_postcode_area(self, found: Located) -> Located:
        nearest = await self.nearest_postcodes([found.point])
        info = nearest[0]
        if info:
            found.outcode, found.borough = info.get("outcode"), info.get("admin_district")
        return found

    async def nearest_postcodes(self, points: list[Point]) -> list[dict | None]:
        """The nearest postcode to each point, 100 at a time (postcodes.io bulk reverse lookup)."""
        answers: list[dict | None] = []
        for start in range(0, len(points), 100):
            batch = points[start : start + 100]
            body = {
                "geolocations": [{"latitude": p.lat, "longitude": p.lon, "limit": 1, "radius": 1000} for p in batch]
            }
            try:
                response = await self.http.post_json(f"{POSTCODES}/postcodes", body, limit=POSTCODES_LIMIT)
                results = response.json().get("result") or []
            except (Blocked, Broken, Gone, ValueError):
                results = [{}] * len(batch)
            for item in results:
                found = (item.get("result") or [None])[0] if item else None
                answers.append(found)
        return answers

    async def outcodes_near(self, point: Point, km: float) -> list[str]:
        """Postcode districts (e.g. "SW9") whose centre is within `km` of a point; the closest first."""
        radius = int(min(max(km, 0.5), 25) * 1000)
        data = await self._postcodes_get(f"/outcodes?lon={point.lon}&lat={point.lat}&radius={radius}&limit=60")
        return [item["outcode"] for item in data or []]

    async def outcodes_in(self, zone: dict) -> list[str]:
        """Postcode districts whose centre falls inside a drawn zone (GeoJSON geometry)."""
        geometry = shape(zone)
        centre = geometry.centroid
        corner_lon, corner_lat = geometry.bounds[0], geometry.bounds[1]
        reach = Point(lat=centre.y, lon=centre.x).km_to(Point(lat=corner_lat, lon=corner_lon)) + 1
        candidates = await self._postcodes_get(
            f"/outcodes?lon={centre.x}&lat={centre.y}&radius={int(min(reach, 25) * 1000)}&limit=100"
        )
        inside = prep(geometry.buffer(0.01))  # about 1 km of slack, so a district on the edge still counts
        return [c["outcode"] for c in candidates or [] if inside.contains(ShapelyPoint(c["longitude"], c["latitude"]))]

    async def _postcodes_get(self, path: str):
        try:
            response = await self.http.get(POSTCODES + path, cache_for=30 * 86400, limit=POSTCODES_LIMIT)
            return response.json().get("result")
        except (Gone, ValueError):
            return None
        except (Blocked, Broken):
            return None

    async def area(self, name: str, city: City = LONDON) -> dict | None:
        """The real shape of a named area: its OpenStreetMap boundary (boroughs, towns), else (in the UK) the ONS
        wards named after it near where it is (Pimlico = Pimlico North + Pimlico South), else the ward it sits in.
        A circle is only the last resort."""
        outline = await self.outline(name, city)
        if outline:
            return outline
        found = await self.locate(name, city)
        if found is None:
            return None
        if city.uk:
            wards = await self._wards(name.split(",")[0].strip(), found.point)
            if wards:
                return wards
        return ShapelyPoint(found.point.lon, found.point.lat).buffer(NEIGHBOURHOOD_DEGREES).__geo_interface__

    async def _wards(self, name: str, near: Point) -> dict | None:
        """ONS electoral wards named after the area and close to it; else the ward at the point itself."""
        cache_key = f"wards:{name.lower()}:{near.lat:.3f},{near.lon:.3f}"
        cached = self._cached(cache_key)
        if cached is not None:
            return cached or None

        common = {"outFields": "WD24NM", "outSR": 4326, "f": "geojson", "geometryPrecision": 5}
        named = {**common, "where": f"UPPER(WD24NM) LIKE '%{name.upper().replace(chr(39), chr(39) * 2)}%'"}
        at_point = {
            **common,
            "where": "1=1",
            "geometry": f"{near.lon},{near.lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
        }
        shape_found = None
        for params in (named, at_point):
            try:
                response = await self.http.get(ONS_WARDS, params=params, cache_for=90 * 86400, limit=ONS_LIMIT)
                features = response.json().get("features") or []
            except (Blocked, Broken, Gone, ValueError):
                features = []
            spot = ShapelyPoint(near.lon, near.lat)
            shapes = [shape(f["geometry"]) for f in features if f.get("geometry")]
            shapes = [s for s in shapes if s.distance(spot) < WARD_SEARCH_DEGREES]  # not a namesake miles away
            if shapes:
                shape_found = unary_union(shapes).__geo_interface__
                break
        self._remember(cache_key, shape_found or {})
        return shape_found

    async def outline(self, name: str, city: City = LONDON) -> dict | None:
        """The boundary of a named area ("Hackney", "Didsbury", "Williamsburg") as GeoJSON, from OpenStreetMap."""
        cache_key = _key("outline", name.strip().lower(), city)
        cached = self._cached(cache_key)
        if cached is not None:
            return cached or None

        params = {
            "q": name,
            "format": "jsonv2",
            "countrycodes": city.country,
            **_inside(city),
            "polygon_geojson": 1,
            "polygon_threshold": 0.0005,  # simplified to about 50 m: plenty for "is this home inside?"
            "limit": 5,
        }
        try:
            response = await self.http.get(NOMINATIM, params=params, cache_for=30 * 86400, limit=NOMINATIM_LIMIT)
            matches = response.json()
        except (Blocked, Broken, Gone, ValueError):
            return None
        # Only real areas: a building or a park that happens to share the name is not "the area".
        outline = next(
            (
                m["geojson"]
                for m in matches
                if m.get("class") in ("boundary", "place")
                and m.get("geojson", {}).get("type") in ("Polygon", "MultiPolygon")
            ),
            None,
        )
        self._remember(cache_key, outline or {})
        return outline

    def _cached(self, key: str):
        row = self.db.one("SELECT data FROM geocache WHERE query=?", (key,))
        return json.loads(row["data"]) if row else None

    def _remember(self, key: str, data) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO geocache(query, data, ts) VALUES(?, ?, ?)", (key, json.dumps(data), now())
        )


def _inside(city: City) -> dict:
    """Nominatim parameters keeping matches inside the city's box (the UK is a whole country: no box needed)."""
    if city.uk:
        return {}
    west, south, east, north = city.bbox
    return {"viewbox": f"{west},{north},{east},{south}", "bounded": 1}
