"""The same home listed twice: on two portals, or relisted under a new id.

Four small classes, each with one job. `Matcher` judges two listings from what they say, `Neighbours` finds the
stored listings worth judging against, `Homes` keeps the groups (a copy points at the earliest listing of its
home, its original), and `Duplicates` ties them together. Nothing here asks the assistant or the network.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Literal

from db import Database, now
from homes.listings import MIN_SQFT, Listing

Match = Literal["same", "different", "unsure"]

MAX_KM = 0.6  # further apart than this, never the same home
SAME_SPOT_KM = 0.15  # listings of one home place it within this distance
MAX_RENT_GAP = 0.12  # a rent this far apart (as a share) is never the same home
SAME_RENT_GAP = 0.05  # one home is advertised at the same rent, give or take
SAME_SIZE_GAP = 0.05
SAME_ADDRESS = 0.5  # how alike the words of two addresses must be (0 to 1)
SAME_TEXT = 0.6  # how alike the words of two descriptions must be
MIN_TEXT_WORDS = 25  # a shorter description says too little to compare
CELL_DEGREES = 0.006  # about 650 m: the grid neighbours are looked up in

# Words every ad uses say nothing about which home it is.
FILLER = frozenset(
    """a an and are as at be by for from has have in is it its of on or that the this to was were will with you your
    property apartment flat house home bedroom bedrooms bed beds bathroom bathrooms rent let letting available
    london offers offer benefits benefit situated located comprises comprising features feature set within
    ideal perfect viewing viewings arrange contact please call""".split()
)
STREET_WORDS = {
    "rd": "road",
    "st": "street",
    "ave": "avenue",
    "sq": "square",
    "ln": "lane",
    "pl": "place",
    "gdns": "gardens",
    "ct": "court",
    "cres": "crescent",
    "dr": "drive",
    "terr": "terrace",
}


class Matcher:
    """Whether two listings are the same home.

    Where it is, its address and its rent are shared by every flat in a building, so they can only rule a pair
    out or make it a candidate. A candidate pair is "same" when the descriptions (or the sizes) agree, and "unsure"
    when neither can be compared: opening the listing's own page may settle it.
    """

    def compare(self, a: Listing, b: Listing) -> Match:
        if a.is_room != b.is_room:
            return "different"
        if None not in (a.bedrooms, b.bedrooms) and a.bedrooms != b.bedrooms:
            return "different"
        rent_gap = self._gap(a.rent_pcm, b.rent_pcm)
        km = a.place.point.km_to(b.place.point) if a.place.point and b.place.point else 0
        if rent_gap > MAX_RENT_GAP or km > MAX_KM:
            return "different"
        if km > SAME_SPOT_KM or rent_gap > SAME_RENT_GAP:
            return "different"
        if self._alike(self._words(a.address), self._words(b.address)) < SAME_ADDRESS:
            return "different"

        size_a, size_b = self._size(a), self._size(b)
        if self._gap(size_a, size_b) > SAME_SIZE_GAP:
            return "different"
        text_a, text_b = self._words(a.description, *a.features), self._words(b.description, *b.features)
        if min(len(text_a), len(text_b)) >= MIN_TEXT_WORDS:
            return "same" if self._alike(text_a, text_b, pairs=True) >= SAME_TEXT else "different"
        return "same" if size_a and size_b else "unsure"

    @staticmethod
    def _gap(x: float | None, y: float | None) -> float:
        """How far apart two numbers are, as a share of the larger one; 0 when either is unknown."""
        return abs(x - y) / max(x, y) if x and y else 0

    @staticmethod
    def _size(listing: Listing) -> int | None:
        return listing.size_sqft if listing.size_sqft and listing.size_sqft >= MIN_SQFT else None

    @staticmethod
    def _words(*texts: str) -> list[str]:
        words = re.findall(r"[a-z0-9]+", " ".join(texts).lower())
        return [STREET_WORDS.get(word, word) for word in words if word not in FILLER]

    @staticmethod
    def _alike(a: list[str], b: list[str], pairs: bool = False) -> float:
        """Cosine of two texts' word counts (word pairs too, for descriptions): 1 for the same words."""

        def counts(words: list[str]) -> Counter:
            found = Counter(words)
            if pairs:
                found.update(zip(words, words[1:]))
            return found

        x, y = counts(a), counts(b)
        dot = sum(count * y[term] for term, count in x.items())
        norm = math.sqrt(sum(n * n for n in x.values()) * sum(n * n for n in y.values()))
        return dot / norm if norm else 0


class Neighbours:
    """A grid of where listings are, so a new listing is only compared with the few stored ones near it that have
    the same bedrooms and a close rent."""

    def __init__(self, db: Database):
        self.db = db

    def place(self, listing: Listing) -> bool:
        """Put the listing on the grid. False when it has no place, or was already compared as it is now."""
        point = listing.place.point
        if point is None:
            return False
        done = self.db.one("SELECT analysed_hash FROM listing_blocks WHERE listing_key=?", (listing.key,))
        if done and done["analysed_hash"] == listing.content_hash:
            return False
        self.db.execute(
            """INSERT INTO listing_blocks(listing_key, bedrooms, rent_pcm, cell_x, cell_y, analysed_hash)
               VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(listing_key) DO UPDATE SET bedrooms=excluded.bedrooms,
               rent_pcm=excluded.rent_pcm, cell_x=excluded.cell_x, cell_y=excluded.cell_y,
               analysed_hash=excluded.analysed_hash""",
            (listing.key, listing.bedrooms, listing.rent_pcm, *self._cell(listing), listing.content_hash),
        )
        return True

    def near(self, listing: Listing) -> list[Listing]:
        """Stored listings that could be the same home as this one."""
        if listing.place.point is None:
            return []
        x, y = self._cell(listing)
        rent = listing.rent_pcm
        rows = self.db.all(
            """SELECT l.data FROM listing_blocks b JOIN listings l ON l.key=b.listing_key
               WHERE b.cell_x BETWEEN ? AND ? AND b.cell_y BETWEEN ? AND ? AND b.listing_key != ?
               AND (? IS NULL OR b.bedrooms IS NULL OR b.bedrooms=?)
               AND (? IS NULL OR b.rent_pcm IS NULL OR b.rent_pcm BETWEEN ? AND ?)""",
            (
                x - 1,
                x + 1,
                y - 1,
                y + 1,
                listing.key,
                listing.bedrooms,
                listing.bedrooms,
                rent,
                round(rent * (1 - MAX_RENT_GAP)) if rent else None,
                round(rent * (1 + MAX_RENT_GAP)) if rent else None,
            ),
        )
        return [Listing.model_validate_json(row["data"]) for row in rows]

    def not_yet_placed(self) -> list[Listing]:
        """Stored listings never compared as they are now."""
        rows = self.db.all(
            """SELECT l.data FROM listings l LEFT JOIN listing_blocks b ON b.listing_key=l.key
               WHERE b.listing_key IS NULL OR b.analysed_hash IS NOT l.content_hash ORDER BY l.first_seen"""
        )
        return [Listing.model_validate_json(row["data"]) for row in rows]

    @staticmethod
    def _cell(listing: Listing) -> tuple[int, int]:
        point = listing.place.point
        assert point is not None
        return int((point.lon + 180) / CELL_DEGREES), int((point.lat + 90) / CELL_DEGREES)


class Homes:
    """Which listings are copies of which. A copy points at its home's original, never at another copy."""

    def __init__(self, db: Database):
        self.db = db

    def original_of(self, key: str) -> str:
        """The earliest listing of the home `key` is a copy of (itself when it is not a copy)."""
        row = self.db.one("SELECT original_key FROM listing_matches WHERE listing_key=?", (key,))
        return row["original_key"] if row else key

    def members(self, key: str) -> list[str]:
        """Every listing of the home `key` belongs to, its original first."""
        original = self.original_of(key)
        copies = self.db.all("SELECT listing_key FROM listing_matches WHERE original_key=?", (original,))
        return [original, *(row["listing_key"] for row in copies)]

    def join(self, key: str, same: list[str]) -> None:
        """Make `key` and the listings it matched one home. Its original is the earliest listing of the homes
        joined: the others, and the copies they had, become copies of it."""
        roots = {self.original_of(member) for member in [key, *same]}
        marks = ",".join("?" * len(roots))
        first_seen = {
            row["key"]: row["first_seen"]
            for row in self.db.all(f"SELECT key, first_seen FROM listings WHERE key IN ({marks})", tuple(roots))
        }
        original = min(roots, key=lambda root: (first_seen.get(root, ""), root))
        for root in roots - {original}:
            self.db.execute("UPDATE listing_matches SET original_key=? WHERE original_key=?", (original, root))
            self.db.execute("INSERT OR REPLACE INTO listing_matches VALUES(?, ?, 1.0, ?)", (root, original, now()))

    def leave(self, key: str) -> None:
        """`key` is no longer a copy of anything."""
        self.db.execute("DELETE FROM listing_matches WHERE listing_key=?", (key,))


class Duplicates:
    def __init__(self, db: Database):
        self.db = db
        self.matcher = Matcher()
        self.neighbours = Neighbours(db)
        self.homes = Homes(db)

    def observe(self, listing: Listing) -> None:
        """Compare a listing that was just saved with the ones it could be a copy of, and record what is found."""
        if not self.neighbours.place(listing):
            return
        same = [other.key for other, match in self._compared(listing) if match == "same"]
        if same:
            self.homes.join(listing.key, same)
        else:
            self.homes.leave(listing.key)

    def unsure(self, listing: Listing) -> bool:
        """True when a stored listing looks like the same home but the text or size is missing to be certain: opening
        the listing's own page would settle it."""
        return any(match == "unsure" for _, match in self._compared(listing))

    def catch_up(self) -> int:
        """Compare every stored listing that has not been compared at its current content (what was stored before
        this existed, and anything saved while it was off). Returns how many were looked at."""
        listings = self.neighbours.not_yet_placed()
        for listing in listings:
            self.observe(listing)
        self.db.commit()
        return len(listings)

    def original_of(self, key: str) -> str:
        return self.homes.original_of(key)

    def others(self, keys: list[str]) -> dict[str, list[dict]]:
        """For each listing, where else the same home is listed: portal, link and rent of every other copy."""
        return {key: [self._summary(member) for member in self.homes.members(key) if member != key] for key in keys}

    def _compared(self, listing: Listing) -> list[tuple[Listing, Match]]:
        return [(other, self.matcher.compare(listing, other)) for other in self.neighbours.near(listing)]

    def _summary(self, key: str) -> dict:
        row = self.db.one("SELECT data FROM listings WHERE key=?", (key,))
        listing = Listing.model_validate_json(row["data"]) if row else None
        return {
            "key": key,
            "portal": listing.portal if listing else "",
            "url": listing.url if listing else "",
            "rent_pcm": listing.rent_pcm if listing else None,
        }
