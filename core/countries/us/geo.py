"""US places from OpenStreetMap and approximate postal search areas from GeoNames."""

import asyncio
import csv
import io
import re
from zipfile import ZipFile

from shapely import STRtree
from shapely.geometry import Point as Spot
from shapely.geometry import box, shape

from core.places.geo import Address, Geo, Located, Point, Suggestion
from core.places.travel import circle

HEADERS = {"User-Agent": "FlatFinder/0.1 (+https://github.com/zikous/flat-finder)"}
ZIP = re.compile(r"(\d{5})(?:-\d{4})?")
AREA_TYPES = {"city", "district", "county", "state", "locality", "suburb", "neighbourhood", "borough"}


class ZipIndex:
    def __init__(self, content):
        with ZipFile(io.BytesIO(content)) as archive, archive.open("US.txt") as stream:
            rows = csv.reader(io.TextIOWrapper(stream, encoding="utf-8"), delimiter="\t")
            self.by_code = {
                row[1]: Located(
                    label=f"{row[2]}, {row[4]} {row[1]}",
                    point=Point(lat=float(row[9]), lon=float(row[10])),
                    postcode=row[1],
                    outcode=row[1],
                    borough=row[5] or None,
                    precision="outcode",
                )
                for row in rows
                if row[0] == "US" and row[9] and row[10]
            }
        self.records = list(self.by_code.values())
        self.tree = STRtree([Spot(r.point.lon, r.point.lat) for r in self.records])

    def in_zone(self, geometry, origin):
        indices = self.tree.query(geometry, predicate="intersects")
        return sorted((self.records[i] for i in indices), key=lambda r: origin.km_to(r.point))

    def nearest(self, point):
        # Search locally so a point abroad cannot inherit a distant US ZIP.
        candidates = self.in_zone(box(point.lon - 1, point.lat - 0.5, point.lon + 1, point.lat + 0.5), point)
        return candidates[0] if candidates and candidates[0].point.km_to(point) <= 25 else None


class UsGeo(Geo):
    def __init__(self, http, db):
        super().__init__(db)
        self.http = http
        self.index = None
        self.lock = asyncio.Lock()

    async def zips(self):
        async with self.lock:
            if self.index is None:
                response = await self.http.get("https://download.geonames.org/export/zip/US.zip", cache_for=30 * 86400)
                self.index = await asyncio.to_thread(ZipIndex, response.content)
            return self.index

    async def suggest(self, query, limit=6):
        query = query.strip()
        if len(query) < 2:
            return []
        if match := ZIP.fullmatch(query):
            found = (await self.zips()).by_code.get(match[1])
            return [Suggestion(label=found.label, point=found.point, kind="area")] if found else []
        response = await self.http.get(
            "https://photon.komoot.io/api/",
            params={"q": query, "countrycode": "us", "lang": "en", "limit": limit},
            cache_for=7 * 86400,
            limit="photon",
            headers=HEADERS,
        )
        results = []
        for feature in response.json()["features"]:
            p = feature["properties"]
            if p.get("countrycode", "").upper() != "US":
                continue
            lon, lat = feature["geometry"]["coordinates"]
            label = p.get("name") or " ".join(filter(None, (p.get("housenumber"), p.get("street"))))
            if label:
                results.append(
                    Suggestion(
                        label=label,
                        detail=", ".join(filter(None, (p.get("city"), p.get("state"), p.get("postcode")))),
                        point=Point(lat=lat, lon=lon),
                        kind="area" if p.get("type") in AREA_TYPES else "place",
                    )
                )
        return results

    async def locate(self, query):
        if match := ZIP.fullmatch(query.strip()):
            return (await self.zips()).by_code.get(match[1])
        results = await self.suggest(query, limit=1)
        if results:
            place = results[0]
            return Located(point=place.point, precision="area" if place.kind == "area" else "street", label=place.label)

    async def area(self, name):
        response = await self.http.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": name,
                "countrycodes": "us",
                "format": "jsonv2",
                "polygon_geojson": 1,
                "polygon_threshold": 0.0005,
                "limit": 4,
            },
            cache_for=30 * 86400,
            limit="nominatim",
            headers=HEADERS,
        )
        for match in response.json():
            geom = match.get("geojson") or {}
            if match.get("category") in {"boundary", "place"} and geom.get("type") in {"Polygon", "MultiPolygon"}:
                return geom
        found = await self.locate(name)
        return circle(found.point, 1.5) if found else None

    async def addresses(self, points):
        index = await self.zips()
        return [Address(outcode=r.outcode, district=r.borough) if (r := index.nearest(p)) else None for p in points]

    async def search_areas_near(self, point, km):
        return await self.search_areas_in(circle(point, km))

    async def search_areas_in(self, zone):
        index = await self.zips()
        geometry = shape(zone)
        if geometry.is_empty:
            return []
        center = geometry.representative_point()
        origin = Point(lat=center.y, lon=center.x)
        matches = index.in_zone(geometry, origin)
        if not matches and (closest := index.nearest(origin)):
            matches = [closest]
        return [r.outcode for r in matches]
