"""Plan portal search areas from a wishlist, in the wishlist's city."""

import os

from places.geo import Geo
from places.travel import ESTIMATE, STREET_DETOUR
from searches.wishlist import Destination, Wishlist

MAX_AREAS = int(os.environ.get("FLAT_FINDER_MAX_AREAS", "10"))  # postcode districts scanned per hunt


def reach_km(destination: Destination) -> float:
    """How far from a destination a home could be and still pass its limit."""
    stretch = 1 + destination.tolerance_pct / 100
    if destination.max_km:
        return destination.max_km * stretch
    speed, overhead = ESTIMATE[destination.mode]
    return max(1.0, ((destination.max_minutes or 0) * stretch - overhead) / 60 * speed / STREET_DETOUR * 1.3)


async def search_areas(geo: Geo, wishlist: Wishlist) -> list[str]:
    """Areas to scan, closest to what matters first. Only UK postcode districts so far: a city without an area
    plan gets none, and only its citywide portals are scanned."""
    if wishlist.city != "london":
        return []
    return await _uk_outcodes(geo, wishlist)


async def _uk_outcodes(geo: Geo, wishlist: Wishlist) -> list[str]:
    """Postcode districts to scan, closest to what matters first, interleaved between destinations."""
    groups: list[list[str]] = []
    included = [z for z in wishlist.zones if z.geometry and not z.avoid]
    if included:
        groups = [await geo.outcodes_in(zone.geometry) for zone in included if zone.geometry]
    else:
        for destination in wishlist.destinations:
            if destination.reach:  # the real area reachable in time
                groups.append(await geo.outcodes_in(destination.reach))
            elif destination.point:
                radius = reach_km(destination) if (destination.max_km or destination.max_minutes) else 3
                groups.append(await geo.outcodes_near(destination.point, radius))
    ordered: list[str] = []
    for rank in range(max((len(g) for g in groups), default=0)):
        for group in groups:
            if rank < len(group) and group[rank] not in ordered:
                ordered.append(group[rank])
    return ordered[:MAX_AREAS]
