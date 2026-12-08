"""What is known about a listing during a hunt, and the investigator who finds out the rest.

A listing arrives with what its portal said. Everything else is a fact found out on demand, and each kind costs
something different, so the appraiser asks for the cheapest fact that some criterion still needs:

    PLACE    where it is: the portal's own guess, then the postcode or street looked up
    PAGE     its own page read: full text, every photo, size, exact availability
    TRIP     the travel time to one destination
    READING  the assistant's reading of the text and photos

Places and readings are kept in the `facts` table, keyed by what they were found out from, so a later hunt does
not pay for them twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum

from assistants.provider import AssistantUnavailable
from db import Database, now
from fetching import Blocked, Broken, Gone
from homes.listings import Listing, Listings, Place
from hunt.sources.portal import Portal
from places.geo import Geo, PositionBatcher
from places.travel import Travel, Trip
from ranking.reading import Reader, Reading
from searches.wishlist import Wishlist

PLACE_VERSION = "position-1"  # change when the way places are worked out changes


class Kind(Enum):
    PLACE = "place"
    PAGE = "page"
    TRIP = "trip"
    READING = "reading"


COSTS = {Kind.PLACE: 1, Kind.PAGE: 3, Kind.TRIP: 3, Kind.READING: 5}


@dataclass(frozen=True)
class Fact:
    kind: Kind
    which: str = ""  # for kinds that come in several: a trip is to one destination

    @property
    def cost(self) -> int:
        return COSTS[self.kind]


PLACE, PAGE, READING = Fact(Kind.PLACE), Fact(Kind.PAGE), Fact(Kind.READING)


def trip_to(destination_id: str) -> Fact:
    return Fact(Kind.TRIP, destination_id)


@dataclass
class Dossier:
    """Everything known about one listing so far."""

    listing: Listing
    place: Place | None = None
    trips: dict[str, Trip | None] = field(default_factory=dict)  # by destination; None: could not be worked out
    page_read: bool = False
    read: bool = False  # the reading was tried; `reading` stays empty if it could not be done
    reading: Reading | None = None
    searching: dict[Fact, asyncio.Future] = field(default_factory=dict, repr=False)

    def knows(self, fact: Fact) -> bool:
        match fact.kind:
            case Kind.PLACE:
                return self.place is not None
            case Kind.PAGE:
                return self.page_read
            case Kind.TRIP:
                return fact.which in self.trips
            case Kind.READING:
                return self.read


@dataclass
class Toolbox:
    """The services a hunt draws on: shared by every search."""

    db: Database
    listings: Listings
    portals: dict[str, Portal]
    geo: Geo
    travel: Travel
    reader: Reader


@dataclass
class Allowance:
    """How much expensive work one hunt may do: spent on the most promising listings first."""

    pages: int = 80
    readings: int = 30
    assistant_down: str | None = None


class Investigator:
    """Finds out facts for one search: what it is looking for, what the renter liked before, what it may spend."""

    def __init__(self, tools: Toolbox, wishlist: Wishlist, taste: list[str], allowance: Allowance):
        self.tools = tools
        self.wishlist = wishlist
        self.taste = taste
        self.allowance = allowance
        self.destinations = {d.id: d for d in wishlist.destinations}
        self.places = PositionBatcher(tools.geo)
        self.found = {"placed": 0, "opened": 0, "trips": 0, "read": 0}  # for the progress report

    async def find_out(self, dossier: Dossier, fact: Fact) -> None:
        """Find out one fact. Asked for twice at once (by two criteria), it is found out once."""
        if dossier.knows(fact):
            return
        if fact not in dossier.searching:
            dossier.searching[fact] = asyncio.ensure_future(self._find_out(dossier, fact))
        await dossier.searching[fact]

    async def _find_out(self, dossier: Dossier, fact: Fact) -> None:
        match fact.kind:
            case Kind.PLACE:
                await self._place(dossier)
            case Kind.PAGE:
                dossier.page_read = True
                dossier.listing = await self.open_page(dossier.listing) or dossier.listing
            case Kind.TRIP:
                await self._trip(dossier, fact.which)
            case Kind.READING:
                await self._read(dossier)

    # --- where it is ---

    async def _place(self, dossier: Dossier) -> None:
        listing = dossier.listing
        spot = listing.place.point.model_dump_json() if listing.place.point else listing.place.outcode
        cached = self._recall(spot or "", "position", PLACE_VERSION)
        place = Place.model_validate(cached) if cached else await self.places.place(listing)
        if not cached and place.precision != "unknown":
            self._remember(spot or "", "position", PLACE_VERSION, place.model_dump())
        dossier.place = place
        if place.point and place != listing.place:  # the map can show it from now on
            dossier.listing, _ = self.tools.listings.save(listing.model_copy(update={"place": place}))
        self.found["placed"] += 1

    async def _trip(self, dossier: Dossier, destination_id: str) -> None:
        await self.find_out(dossier, PLACE)
        destination = self.destinations[destination_id]
        origin = dossier.place.point if dossier.place else None
        trip = None
        if origin and destination.point:
            trip = await self.tools.travel.trip(origin, destination.point, destination.mode)
            self.found["trips"] += 1
        dossier.trips[destination_id] = trip

    # --- its own page ---

    async def open_page(self, listing: Listing) -> Listing | None:
        """The listing with its own page read and stored (it costs one of the allowed pages); None if it can't be."""
        if listing.detailed:
            return listing
        portal = self.tools.portals.get(listing.portal)
        if portal is None or self.allowance.pages <= 0:
            return None
        self.allowance.pages -= 1
        try:
            opened = await portal.open(listing.model_copy(deep=True))
        except (Blocked, Broken, Gone):
            return None
        self.found["opened"] += 1
        stored, _ = self.tools.listings.save(opened)
        return stored

    # --- the assistant's reading ---

    async def _read(self, dossier: Dossier) -> None:
        await self.find_out(dossier, PAGE)  # the full text and every photo
        dossier.read = True
        listing = dossier.listing
        basis = self.tools.reader.basis(self.wishlist, self.taste)
        version = hashlib.sha256(basis.encode()).hexdigest()[:16]
        cached = self._recall(listing.content_hash, "reading", version)
        if cached:
            dossier.reading = Reading.model_validate(cached)
            return
        if self.allowance.assistant_down or self.allowance.readings <= 0:
            return
        self.allowance.readings -= 1
        try:
            dossier.reading = await self.tools.reader.read(listing, self.wishlist, self.taste)
        except AssistantUnavailable as error:
            self.allowance.assistant_down = str(error)
            return
        self._remember(listing.content_hash, "reading", version, dossier.reading.model_dump())
        self.found["read"] += 1

    # --- the facts table ---

    def _recall(self, key: str, fact: str, version: str):
        row = self.tools.db.one(
            "SELECT data FROM facts WHERE listing_hash=? AND fact=? AND version=?", (key, fact, version)
        )
        return json.loads(row["data"]) if row else None

    def _remember(self, key: str, fact: str, version: str, data) -> None:
        self.tools.db.execute(
            "INSERT OR REPLACE INTO facts(listing_hash, fact, version, data, learned_at) VALUES(?, ?, ?, ?, ?)",
            (key, fact, version, json.dumps(data), now()),
        )
