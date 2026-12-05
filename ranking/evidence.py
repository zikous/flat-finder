"""Facts about a listing, learned only when a criterion asks for them, at most once, and remembered.

A FactSheet holds what is known about one listing during a hunt. Asking for a fact that is already being
learned waits for the same future instead of starting the work again. Facts that cost real work (the
listing's own page, its position, the assistant's reading) are also kept in the `facts` table, keyed by the
listing's content, so another hunt or another search reuses them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass

from assistants.provider import AssistantUnavailable
from homes.listings import Listing, Listings, Place
from hunt.sources.portal import Portal
from places.geo import Geo
from places.listing_position import PositionBatcher
from places.travel import Travel
from ranking.reading import Reader, Reading
from searches.wishlist import Destination, Wish
from shared.database import Database, now
from shared.http_client import Blocked, Broken, Gone

POSITION_VERSION = "position-1"
# How expensive each kind of fact is: the appraiser asks for cheaper ones first.
COST = {"listing": 0, "position": 1, "details": 3, "trip": 3, "wish": 5}


def cost_of(fact: str) -> int:
    return COST[fact.split(":", 1)[0]]


@dataclass
class Budget:
    """How much expensive work one hunt may do. Spent on the most promising listings first."""

    details: int = 80
    readings: int = 30
    assistant_down: str | None = None


class FactSheet:
    def __init__(self, listing: Listing, learner: Learner):
        self.known: dict = {"listing": listing}
        self.reading: Reading | None = None
        self._learner = learner
        self._learning: dict[str, asyncio.Future] = {}

    @property
    def listing(self) -> Listing:
        return self.known["listing"]

    async def learn(self, fact: str) -> None:
        if fact in self.known:
            return
        if fact not in self._learning:
            self._learning[fact] = asyncio.ensure_future(self._learner.produce(self, fact))
        await self._learning[fact]


class Learner:
    """Knows how to learn each kind of fact."""

    def __init__(
        self,
        db: Database,
        listings: Listings,
        portals: dict[str, Portal],
        geo: Geo,
        travel: Travel,
        reader: Reader,
        destinations: list[Destination],
        wishes: list[Wish],
        taste: list[str],
        budget: Budget,
    ):
        self.db = db
        self.listings = listings
        self.portals = portals
        self.geo = geo
        self.travel = travel
        self.reader = reader
        self.destinations = {d.id: d for d in destinations}
        self.wishes = wishes
        self.taste = taste
        self.budget = budget
        self.counts = {"placed": 0, "opened": 0, "trips": 0, "read": 0}
        self._positions = PositionBatcher(geo)

    async def produce(self, sheet: FactSheet, fact: str) -> None:
        kind, _, name = fact.partition(":")
        if kind == "details":
            sheet.known["details"] = await self._details(sheet)
        elif kind == "position":
            place = await self._position(sheet.listing)
            sheet.known["position"] = place
            if place.point and place != sheet.listing.place:
                listing = sheet.listing.model_copy(update={"place": place})
                sheet.known["listing"], _ = self.listings.save(listing)  # the map can show it from now on
            self.counts["placed"] += 1
        elif kind == "trip":
            await sheet.learn("position")
            place: Place = sheet.known["position"]
            destination = self.destinations[name]
            if place.point is None or destination.point is None:
                sheet.known[fact] = None
            else:
                sheet.known[fact] = await self.travel.trip(place.point, destination.point, destination.mode)
                self.counts["trips"] += 1
        elif kind == "wish":
            reading = await self.read(sheet)
            for wish in self.wishes:
                sheet.known[f"wish:{wish.id}"] = reading.check(wish.id) if reading else None
        else:
            raise KeyError(f"No way to learn '{fact}'")

    # --- the listing's own page ----------------------------------------------------------------------------------

    async def _details(self, sheet: FactSheet) -> bool:
        listing = sheet.listing
        if listing.detailed:
            return True
        opened = await self.open_page(listing)
        if opened:
            sheet.known["listing"] = opened
        return opened is not None

    async def open_page(self, listing: Listing) -> Listing | None:
        """Read a listing's own page and store it (spends one of the hunt's page openings); None if it can't be."""
        portal = self.portals.get(listing.portal)
        if portal is None or self.budget.details <= 0:
            return None
        self.budget.details -= 1
        try:
            opened = await portal.open(listing.model_copy(deep=True))
        except (Blocked, Broken, Gone):
            return None
        merged, _ = self.listings.save(opened)
        self.counts["opened"] += 1
        return merged

    # --- where it is ---------------------------------------------------------------------------------------------

    async def _position(self, listing: Listing) -> Place:
        key = (listing.place.point.model_dump_json() if listing.place.point else listing.place.outcode) or ""
        cached = self._recall(key, "position", POSITION_VERSION)
        if cached:
            return Place.model_validate(cached)
        place = await self._positions.place(listing)
        if place.precision != "unknown":
            self._remember(key, "position", POSITION_VERSION, place.model_dump())
        return place

    # --- what the assistant reads --------------------------------------------------------------------------------

    async def read(self, sheet: FactSheet) -> Reading | None:
        """The assistant's reading of the listing's text and photos (cached; spends one reading of the budget)."""
        await sheet.learn("details")
        listing = sheet.listing
        basis = self.reader.basis(self.wishes, self.taste)
        version = hashlib.sha256(basis.encode()).hexdigest()[:16]
        cached = self._recall(listing.content_hash, "reading", version)
        if cached:
            sheet.reading = Reading.model_validate(cached)
            return sheet.reading
        if self.budget.assistant_down or self.budget.readings <= 0:
            return None
        self.budget.readings -= 1
        try:
            reading = await self.reader.read(listing, self.wishes, self.taste)
        except AssistantUnavailable as error:
            self.budget.assistant_down = str(error)
            return None
        self._remember(listing.content_hash, "reading", version, reading.model_dump())
        self.counts["read"] += 1
        sheet.reading = reading
        return reading

    # --- the durable part ----------------------------------------------------------------------------------------

    def _recall(self, listing_hash: str, fact: str, version: str):
        row = self.db.one(
            "SELECT data FROM facts WHERE listing_hash=? AND fact=? AND version=?", (listing_hash, fact, version)
        )
        return json.loads(row["data"]) if row else None

    def _remember(self, listing_hash: str, fact: str, version: str, data) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO facts(listing_hash, fact, version, data, learned_at) VALUES(?, ?, ?, ?, ?)",
            (listing_hash, fact, version, json.dumps(data), now()),
        )
