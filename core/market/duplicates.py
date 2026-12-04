"""The same home listed twice: on two portals, or relisted under a new id.

Every listing that is saved is compared with the few stored listings that could be the same home (see
`listing_blocks`). Above SAME_HOME the newer one becomes a copy of the older: `listing_matches` points it at the
original. Nothing here asks the assistant or the network, so it costs next to nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.market.listing import Listing
from core.market.similarity import Comparison, Signature, compare
from infra.db import Database, now

SAME_HOME = 0.90  # at or above this score two listings are the same home
CELL_DEGREES = 0.006  # about 650 m: the grid candidates are looked up in
RENT_BAND = 0.12  # candidates' rents are within this share of the listing's (the same limit as similarity.py)


@dataclass(frozen=True)
class Candidate:
    key: str
    first_seen: str
    comparison: Comparison


def cell_of(listing: Listing) -> tuple[int, int] | None:
    point = listing.place.point
    if point is None:
        return None
    return int((point.lon + 180) / CELL_DEGREES), int((point.lat + 90) / CELL_DEGREES)


class Duplicates:
    def __init__(self, db: Database):
        self.db = db

    # --- finding copies ------------------------------------------------------------------------------------------

    def observe(self, listing: Listing) -> None:
        """Compare a listing that was just saved with the ones it could be a copy of, and record what is found."""
        cell = cell_of(listing)
        if cell is None:
            return  # without a place there is nothing to narrow the search down with
        done = self.db.one("SELECT analysed_hash FROM listing_blocks WHERE listing_key=?", (listing.key,))
        if done and done["analysed_hash"] == listing.content_hash:
            return
        self.db.execute(
            """INSERT INTO listing_blocks(listing_key, bedrooms, rent_pcm, cell_x, cell_y, analysed_hash)
               VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(listing_key) DO UPDATE SET bedrooms=excluded.bedrooms,
               rent_pcm=excluded.rent_pcm, cell_x=excluded.cell_x, cell_y=excluded.cell_y,
               analysed_hash=excluded.analysed_hash""",
            (listing.key, listing.bedrooms, listing.rent_pcm, *cell, listing.content_hash),
        )
        same = [c for c in self._candidates(listing, cell) if c.comparison.score >= SAME_HOME]
        if same:
            self._join(listing.key, same)
        else:
            self.db.execute("DELETE FROM listing_matches WHERE listing_key=?", (listing.key,))

    def unsure(self, listing: Listing) -> bool:
        """True when a stored listing looks like the same home but the text or size is missing to be certain: opening
        the listing's own page would settle it."""
        cell = cell_of(listing)
        return cell is not None and any(c.comparison.undecided for c in self._candidates(listing, cell))

    def _candidates(self, listing: Listing, cell: tuple[int, int]) -> list[Candidate]:
        x, y = cell
        rent = listing.rent_pcm
        rows = self.db.all(
            """SELECT l.key, l.data, l.first_seen FROM listing_blocks b JOIN listings l ON l.key=b.listing_key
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
                round(rent * (1 - RENT_BAND)) if rent else None,
                round(rent * (1 + RENT_BAND)) if rent else None,
            ),
        )
        mine = Signature.of(listing)
        return [
            Candidate(
                row["key"], row["first_seen"], compare(mine, Signature.of(Listing.model_validate_json(row["data"])))
            )
            for row in rows
        ]

    def _join(self, key: str, same: list[Candidate]) -> None:
        """Put a listing in one group with everything it matched. The group's original is its earliest listing;
        groups that this listing bridges are merged into it."""
        first_seen = {c.key: c.first_seen for c in same}
        own = self.db.one("SELECT first_seen FROM listings WHERE key=?", (key,))
        first_seen[key] = own["first_seen"] if own else now()
        roots = {self.original_of(member) for member in first_seen}
        for root in roots - first_seen.keys():
            row = self.db.one("SELECT first_seen FROM listings WHERE key=?", (root,))
            first_seen[root] = row["first_seen"] if row else now()
        original = min(roots, key=lambda root: (first_seen[root], root))

        best = {c.key: c.comparison.score for c in same}
        t = now()
        for root in roots - {original}:  # a group joins the one that began first, copies and all
            self.db.execute("UPDATE listing_matches SET original_key=? WHERE original_key=?", (original, root))
            self.db.execute(
                """INSERT INTO listing_matches VALUES(?, ?, ?, ?)
                   ON CONFLICT(listing_key) DO UPDATE SET original_key=excluded.original_key""",
                (root, original, best.get(root, 1.0), t),
            )
        if key != original:
            self.db.execute(
                """INSERT INTO listing_matches VALUES(?, ?, ?, ?)
                   ON CONFLICT(listing_key) DO UPDATE SET original_key=excluded.original_key, score=excluded.score,
                   matched_at=excluded.matched_at""",
                (key, original, max(best.values()), t),
            )

    def catch_up(self) -> int:
        """Compare every stored listing that has not been compared at its current content (what was stored before
        this existed, and anything saved while it was off). Returns how many were looked at."""
        rows = self.db.all(
            """SELECT l.data FROM listings l LEFT JOIN listing_blocks b ON b.listing_key=l.key
               WHERE b.listing_key IS NULL OR b.analysed_hash IS NOT l.content_hash ORDER BY l.first_seen"""
        )
        for row in rows:
            self.observe(Listing.model_validate_json(row["data"]))
        self.db.commit()
        return len(rows)

    # --- asking about groups -------------------------------------------------------------------------------------

    def original_of(self, key: str) -> str:
        """The earliest listing of the home `key` is a copy of (itself when it is not a copy)."""
        row = self.db.one("SELECT original_key FROM listing_matches WHERE listing_key=?", (key,))
        return row["original_key"] if row else key

    def others(self, keys: list[str]) -> dict[str, list[dict]]:
        """For each listing, where else the same home is listed: portal, link and rent of every other member."""
        if not keys:
            return {}
        marks = ",".join("?" * len(keys))
        originals = {
            row["listing_key"]: row["original_key"]
            for row in self.db.all(
                f"SELECT listing_key, original_key FROM listing_matches WHERE listing_key IN ({marks})", tuple(keys)
            )
        }
        root_of = {key: originals.get(key, key) for key in keys}
        roots = tuple(set(root_of.values()))
        members: dict[str, list[str]] = {root: [root] for root in roots}
        marks = ",".join("?" * len(roots))
        for row in self.db.all(
            f"SELECT listing_key, original_key FROM listing_matches WHERE original_key IN ({marks})", roots
        ):
            members[row["original_key"]].append(row["listing_key"])

        wanted = {member for group in members.values() for member in group}
        info = {
            row["key"]: _summary(row["data"])
            for row in self.db.all(
                f"SELECT key, data FROM listings WHERE key IN ({','.join('?' * len(wanted))})", tuple(wanted)
            )
        }
        return {
            key: [info[member] for member in members[root_of[key]] if member != key and member in info] for key in keys
        }


def _summary(data: str) -> dict:
    listing = Listing.model_validate_json(data)
    return {"key": listing.key, "portal": listing.portal, "url": listing.url, "rent_pcm": listing.rent_pcm}
