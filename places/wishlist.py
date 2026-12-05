"""Resolve wishlist destinations and zones."""

from __future__ import annotations

from dataclasses import dataclass

from places.geo import Geo
from places.travel import Travel, circle
from searches.saved import NotFound
from searches.wishlist import Wishlist


@dataclass
class WishlistLocations:
    geo: Geo
    travel: Travel

    async def resolve(self, wishlist: Wishlist) -> Wishlist:
        """Look up every destination and named area that is not on the map yet."""
        for destination in wishlist.destinations:
            if destination.point is None:
                found = await self.geo.locate(destination.query)
                destination.point = found.point if found else None
            # The real area reachable in time (worked out again only when the place or its limit changes).
            key = destination.reach_key()
            if key is None or destination.point is None:
                destination.reach = destination.reach_basis = None
            elif key != destination.reach_basis:
                stretch = 1 + destination.tolerance_pct / 100
                if destination.max_minutes:
                    minutes = destination.max_minutes * stretch
                    destination.reach = await self.travel.reach(destination.point, minutes, destination.mode)
                else:
                    destination.reach = circle(destination.point, (destination.max_km or 0) * stretch)
                destination.reach_basis = key if destination.reach else None
        for zone in wishlist.zones:
            if zone.geometry is None and zone.radius_km and zone.point:
                zone.geometry = circle(zone.point, zone.radius_km)
            elif zone.geometry is None:
                zone.geometry = await self.geo.area(zone.label)
                found = await self.geo.locate(zone.label)
                zone.point = zone.point or (found.point if found else None)
        return wishlist

    async def find_area(self, query: str) -> dict:
        """The real shape of a named area (a neighbourhood, a borough, a town), to search in or to avoid."""
        geometry = await self.geo.area(query)
        if geometry is None:
            raise NotFound(f"Couldn't find the area “{query}”")
        found = await self.geo.locate(query)
        point = found.point.model_dump() if found else None
        return {"label": query.split(",")[0].strip(), "geometry": geometry, "point": point}

    async def suggest_place(self, query: str) -> list[dict]:
        """Places matching what the renter is typing, for the place picker."""
        return [suggestion.model_dump() for suggestion in await self.geo.suggest(query)]
