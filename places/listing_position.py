"""Batch reverse geocoding for listings arriving during a hunt."""

import asyncio

from homes.listings import Listing, Place
from places.cities import city_at
from places.geo import Geo

BATCH_WAIT_SECONDS = 0.15


class PositionBatcher:
    """Places listings in batches: requests arriving within 150 ms share one postcodes.io bulk call."""

    def __init__(self, geo: Geo):
        self.geo = geo
        self._waiting: list[tuple[Listing, asyncio.Future]] = []
        self._timer: asyncio.TimerHandle | None = None

    async def place(self, listing: Listing) -> Place:
        if listing.place.point is not None and not city_at(listing.place.point).uk:
            return listing.place  # postcodes.io knows only the UK; the portal's position is all there is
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
