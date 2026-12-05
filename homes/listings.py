"""A home on offer, as one portal describes it, and how we remember it."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from itertools import batched
from typing import Literal

from pydantic import BaseModel

from places.geometry import Point, Precision
from storage.database import Database, now


class Photo(BaseModel):
    url: str  # the full-size original, shown in the web app
    kind: Literal["photo", "floorplan"] = "photo"


class Place(BaseModel):
    """Where a listing is, as precisely as we know."""

    point: Point | None = None
    precision: Precision = "unknown"
    postcode: str | None = None
    outcode: str | None = None
    district: str | None = None  # local authority, e.g. "Hackney" or "Manchester"


Furnishing = Literal["furnished", "unfurnished", "part-furnished"]
MIN_SQFT = 100  # anything smaller is a placeholder, not a real floor area


class Listing(BaseModel):
    portal: str
    source_id: str
    url: str
    title: str = ""
    address: str = ""
    rent_pcm: int | None = None
    bedrooms: int | None = None
    bathrooms: int | None = None
    kind: str | None = None  # "flat", "house", "studio", "room"... as the portal says
    furnishing: Furnishing | None = None
    available: str | None = None  # ISO date, or "now"
    size_sqft: int | None = None
    description: str = ""
    features: list[str] = []
    photos: list[Photo] = []
    place: Place = Place()
    added: str | None = None  # ISO datetime the portal says it was listed
    is_room: bool = False
    detailed: bool = False  # its own page has been read: full description, every photo

    @property
    def key(self) -> str:
        return f"{self.portal}:{self.source_id}"

    @property
    def content_hash(self) -> str:
        """Changes when what the listing says changes, so anything learned from it is re-learned."""
        meaning = self.model_dump(include={"title", "rent_pcm", "bedrooms", "description", "features", "available"})
        meaning["photos"] = [photo.url for photo in self.photos]
        return hashlib.sha256(json.dumps(meaning, sort_keys=True).encode()).hexdigest()[:20]

    @property
    def text(self) -> str:
        """Everything the listing says, as one text."""
        return "\n".join(part for part in [self.title, self.address, self.description, *self.features] if part)

    def merge(self, newer: Listing) -> Listing:
        """The newer sighting wins for what changes (rent, availability); never lose richer detail-page data."""
        merged = newer.model_copy()
        if self.detailed and not newer.detailed:
            merged.description = (
                self.description if len(self.description) > len(newer.description) else newer.description
            )
            merged.photos = self.photos
            merged.size_sqft = newer.size_sqft or self.size_sqft
            merged.features = list(dict.fromkeys(newer.features + self.features))
            merged.detailed = True
        merged.furnishing = newer.furnishing or self.furnishing
        merged.bathrooms = newer.bathrooms or self.bathrooms
        if self.place.precision != "unknown" and newer.place.point is None:
            merged.place = self.place
        return merged


class Listings:
    """Where listings and their price history are kept."""

    def __init__(self, db: Database):
        self.db = db
        self._observers: list[Callable[[Listing], None]] = []

    def observe(self, observer: Callable[[Listing], None]) -> None:
        """Call `observer` with every listing that is saved (once it is stored)."""
        self._observers.append(observer)

    def get(self, key: str) -> Listing | None:
        row = self.db.one("SELECT data FROM listings WHERE key=?", (key,))
        return Listing.model_validate_json(row["data"]) if row else None

    def save(self, listing: Listing) -> tuple[Listing, int | None]:
        """Store a sighting, merged with what we knew. Returns the merged listing and the previous rent."""
        known = self.get(listing.key)
        merged = known.merge(listing) if known else listing
        t = now()
        self.db.execute(
            """INSERT INTO listings(key, data, content_hash, first_seen, last_seen) VALUES(?, ?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET data=excluded.data, content_hash=excluded.content_hash,
               last_seen=excluded.last_seen""",
            (merged.key, merged.model_dump_json(), merged.content_hash, t, t),
        )
        if merged.rent_pcm is not None and (known is None or known.rent_pcm != merged.rent_pcm):
            self.db.execute("INSERT INTO price_history VALUES(?, ?, ?)", (merged.key, merged.rent_pcm, t))
        for observer in self._observers:
            observer(merged)
        return merged, known.rent_pcm if known else None

    def price_drops(self, keys: list[str]) -> dict[str, int]:
        """Fetch the latest rent change for each listing and return only decreases."""
        drops = {}
        for batch in batched(dict.fromkeys(keys), 500):
            marks = ",".join("?" for _ in batch)
            rows = self.db.all(
                f"""SELECT listing_key, drop_amount FROM (
                        SELECT listing_key, LEAD(rent) OVER latest - rent AS drop_amount,
                               ROW_NUMBER() OVER latest AS position
                        FROM price_history WHERE listing_key IN ({marks})
                        WINDOW latest AS (PARTITION BY listing_key ORDER BY seen_at DESC, rowid DESC)
                    ) WHERE position=1 AND drop_amount>0""",
                batch,
            )
            drops.update((row["listing_key"], row["drop_amount"]) for row in rows)
        return drops

    def price_history(self, key: str) -> list[dict]:
        return self.db.all(
            "SELECT rent, seen_at FROM price_history WHERE listing_key=? ORDER BY seen_at, rowid", (key,)
        )

    def title(self, key: str) -> str:
        listing = self.get(key)
        return (listing.title or listing.address) if listing else key
