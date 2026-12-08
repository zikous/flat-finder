"""Appraisals as the renter meets them: kept per search, listed, opened one by one, and given feedback.

`Appraisals` is the record: every SQL query about what was appraised and what the renter did with it.
`Results` is what the web app asks for: the lists, one listing in full, and the limits worth relaxing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from db import Database, now
from fetching import Blocked, Broken, Gone
from homes.duplicates import Duplicates
from homes.listings import Listing, Listings, Place
from hunt.sources.portal import Portal
from ranking.appraisal import Appraisal
from searches.saved import NotFound, Searches

Sort = Literal["score", "price", "newest"]
FEEDBACK = ("none", "saved", "dismissed")
# How much a limit can be raised in one click, by kind of limit: its unit, then the steps on offer.
RAISE_STEPS = {"budget": ("£", (50, 100, 200)), "commute": ("min", (5, 10, 15)), "near": ("km", (0.5, 1, 2))}


def _verdict_rank(alias: str) -> str:
    return f"CASE {alias}.verdict WHEN 'match' THEN 0 WHEN 'maybe' THEN 1 ELSE 2 END"


# A copy of a home this search already has is not listed twice: the original stands for it as long as it is still
# up and at least as good, and a home the renter dismissed stays dismissed when it turns up again.
NOT_A_COPY = f"""NOT EXISTS (
    SELECT 1 FROM listing_matches m
    JOIN appraisals o ON o.search_id=a.search_id AND o.listing_key=m.original_key
    LEFT JOIN feedback g ON g.search_id=o.search_id AND g.listing_key=o.listing_key
    WHERE m.listing_key=a.listing_key
      AND (g.state='dismissed' OR (o.removed_at IS NULL AND {_verdict_rank("o")} <= {_verdict_rank("a")})))"""
# What the renter can see: still up, not dismissed, not a copy.
SHOWN = f"a.removed_at IS NULL AND COALESCE(f.state, 'none') != 'dismissed' AND {NOT_A_COPY}"
# A listing as it stands in one search: its appraisal, the listing itself and the renter's feedback.
APPRAISED = """SELECT a.listing_key, a.verdict, a.score, a.data AS appraisal, a.first_seen, a.removed_at,
                      l.data AS listing, COALESCE(f.state, 'none') AS state, COALESCE(f.note, '') AS note
               FROM appraisals a JOIN listings l ON l.key=a.listing_key
               LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key"""
FEEDBACK_JOIN = "LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key"


class Appraisals:
    """The record of what was appraised in each search, and what the renter did with it."""

    def __init__(self, db: Database):
        self.db = db

    # --- writing ---

    def save(self, search_id: int, listing: Listing, appraisal: Appraisal) -> str | None:
        """Store an appraisal. Returns the previous verdict (None if this search had never seen the listing)."""
        previous = self.db.one(
            "SELECT verdict FROM appraisals WHERE search_id=? AND listing_key=?", (search_id, listing.key)
        )
        t = now()
        self.db.execute(
            """INSERT INTO appraisals(search_id, listing_key, verdict, score, data, eval_key, first_seen, last_seen)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(search_id, listing_key) DO UPDATE SET verdict=excluded.verdict, score=excluded.score,
               data=excluded.data, eval_key=excluded.eval_key, last_seen=excluded.last_seen, removed_at=NULL""",
            (
                search_id,
                listing.key,
                appraisal.verdict,
                appraisal.score,
                appraisal.model_dump_json(),
                listing.content_hash,
                t,
                t,
            ),
        )
        return previous["verdict"] if previous else None

    def touch(self, search_id: int, key: str) -> None:
        """The listing is still up, though this hunt did not appraise it again."""
        self.db.execute(
            "UPDATE appraisals SET last_seen=?, removed_at=NULL WHERE search_id=? AND listing_key=?",
            (now(), search_id, key),
        )

    def mark_removed(self, search_id: int, portal: str, before: str) -> int:
        """Listings of a fully scanned portal that this hunt did not see again have been taken down."""
        cursor = self.db.execute(
            """UPDATE appraisals SET removed_at=? WHERE search_id=? AND removed_at IS NULL AND last_seen < ?
               AND listing_key LIKE ?""",
            (now(), search_id, before, f"{portal}:%"),
        )
        return cursor.rowcount

    def set_feedback(self, search_id: int, key: str, state: str | None, note: str | None) -> dict:
        current = self.db.one("SELECT state, note FROM feedback WHERE search_id=? AND listing_key=?", (search_id, key))
        state = state if state is not None else (current["state"] if current else "none")
        note = note if note is not None else (current["note"] if current else "")
        self.db.execute(
            """INSERT INTO feedback(search_id, listing_key, state, note, updated_at) VALUES(?, ?, ?, ?, ?)
               ON CONFLICT(search_id, listing_key) DO UPDATE SET state=excluded.state, note=excluded.note,
               updated_at=excluded.updated_at""",
            (search_id, key, state, note, now()),
        )
        self.db.commit()
        return {"state": state, "note": note}

    # --- reading ---

    def counts(self, search_id: int) -> dict[str, int]:
        rows = self.db.all(
            f"SELECT a.verdict, COUNT(*) AS n FROM appraisals a {FEEDBACK_JOIN} "
            f"WHERE a.search_id=? AND {SHOWN} GROUP BY a.verdict",
            (search_id,),
        )
        return {"match": 0, "maybe": 0, "reject": 0} | {row["verdict"]: row["n"] for row in rows}

    def listed(
        self, search_id: int, verdicts: list[str], sort: Sort, saved_only: bool, include_dismissed: bool, limit: int
    ) -> list[dict]:
        where = [f"a.search_id=? AND a.verdict IN ({','.join('?' * len(verdicts))}) AND a.removed_at IS NULL"]
        where.append(NOT_A_COPY)
        if saved_only:
            where.append("f.state='saved'")
        elif not include_dismissed:
            where.append("COALESCE(f.state, 'none') != 'dismissed'")
        order = {
            "score": f"{_verdict_rank('a')}, a.score DESC",
            "price": "json_extract(l.data, '$.rent_pcm') ASC",
            "newest": "a.first_seen DESC",
        }[sort]
        rows = self.db.all(
            f"{APPRAISED} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?", (search_id, *verdicts, limit)
        )
        return [_decoded(row) for row in rows]

    def one(self, search_id: int, key: str) -> dict | None:
        row = self.db.one(f"{APPRAISED} WHERE a.search_id=? AND a.listing_key=?", (search_id, key))
        return _decoded(row) if row else None

    def refused(self, search_id: int) -> list[Appraisal]:
        rows = self.db.all(
            f"SELECT a.data FROM appraisals a {FEEDBACK_JOIN} WHERE a.search_id=? AND a.verdict='reject' AND {SHOWN}",
            (search_id,),
        )
        return [Appraisal.model_validate_json(row["data"]) for row in rows]

    def taste(self, search_id: int, limit: int = 12) -> list[str]:
        """Short notes on what the renter liked and disliked, for the assistant's next readings."""
        rows = self.db.all(
            """SELECT f.state, f.note, l.data FROM feedback f JOIN listings l ON l.key=f.listing_key
               WHERE f.search_id=? AND (f.state != 'none' OR f.note != '') ORDER BY f.updated_at DESC LIMIT ?""",
            (search_id, limit),
        )
        notes = []
        for row in rows:
            title = json.loads(row["data"]).get("title") or "a listing"
            verb = {"saved": "Liked", "dismissed": "Dismissed"}.get(row["state"], "Noted")
            notes.append(f"{verb} {title}" + (f": {row['note']}" if row["note"] else ""))
        return notes


def _decoded(row: dict) -> dict:
    row = dict(row)
    return {**row, "appraisal": json.loads(row["appraisal"]), "listing": json.loads(row["listing"])}


def card(listing: Listing, appraisal: Appraisal, place: Place | None = None) -> dict:
    """The small version of a result, for lists and live updates."""
    point = (place or listing.place).point
    return {
        "key": listing.key,
        "portal": listing.portal,
        "url": listing.url,
        "title": listing.title,
        "address": listing.address,
        "rent_pcm": listing.rent_pcm,
        "bedrooms": listing.bedrooms,
        "photos": [photo.url for photo in listing.photos if photo.kind == "photo"],
        "point": point.model_dump() if point else None,
        "verdict": appraisal.verdict,
        "score": appraisal.score,
        "complete": appraisal.complete,
        "caveats": appraisal.caveats[:2],
    }


@dataclass
class Results:
    searches: Searches
    appraisals: Appraisals
    listings: Listings
    duplicates: Duplicates
    portals: list[Portal]

    def list(
        self,
        search_id: int,
        verdicts: list[str] | None = None,
        sort: Sort = "score",
        saved_only: bool = False,
        include_dismissed: bool = False,
        limit: int = 100,
    ) -> dict:
        """Appraised listings of a search, best first, with how many there are of each verdict."""
        self.searches.get(search_id)
        rows = self.appraisals.listed(
            search_id, verdicts or ["match", "maybe"], sort, saved_only, include_dismissed, limit
        )
        keys = [row["listing_key"] for row in rows]
        elsewhere, drops = self.duplicates.others(keys), self.listings.price_drops(keys)
        items = [self._card(row, elsewhere[row["listing_key"]], drops.get(row["listing_key"], 0)) for row in rows]
        return {"counts": self.appraisals.counts(search_id), "items": items}

    async def listing(self, search_id: int, key: str) -> dict:
        """One listing in full: all its photos, every judgement, what the assistant saw, its price history."""
        row = self.appraisals.one(search_id, key)
        if row is None:
            raise NotFound("That listing is not in this search")
        listing = await self._opened(Listing.model_validate(row["listing"]))
        history = self.listings.price_history(key)
        drop = max(0, history[-2]["rent"] - history[-1]["rent"]) if len(history) >= 2 else 0
        return {
            "listing": listing.model_dump(),
            "appraisal": row["appraisal"],
            "card": self._card({**row, "listing": listing.model_dump()}, self.duplicates.others([key])[key], drop),
            "price_history": history,
            "feedback": {"state": row["state"], "note": row["note"]},
        }

    def give_feedback(self, search_id: int, key: str, state: str | None = None, note: str | None = None) -> dict:
        """Save or dismiss a listing (state: saved, dismissed or none) and/or attach a note. What the renter does
        teaches the assistant their taste for the next readings."""
        if state is not None and state not in FEEDBACK:
            raise ValueError("state must be saved, dismissed or none")
        return self.appraisals.set_feedback(search_id, key, state, note)

    def near_misses(self, search_id: int) -> list[dict]:
        """Which limits, raised a little, would let refused homes through, and how many: cheaper to learn than
        hunting again with a guess. Only homes that failed one limit, as far as they were checked."""
        self.searches.get(search_id)
        gaps: dict[str, list[float]] = {}
        labels: dict[str, str] = {}
        for appraisal in self.appraisals.refused(search_id):
            failed = [j for j in appraisal.judgements if j.outcome == "fail"]
            if len(failed) == 1 and failed[0].raise_by is not None:
                gaps.setdefault(failed[0].criterion, []).append(failed[0].raise_by)
                labels[failed[0].criterion] = failed[0].label
        offers = [(criterion, *_steps_worth_offering(criterion, found)) for criterion, found in gaps.items()]
        return [
            {"criterion": criterion, "label": labels[criterion], "unit": unit, "steps": steps}
            for criterion, unit, steps in sorted(offers, key=lambda offer: -(offer[2][-1]["homes"] if offer[2] else 0))
            if steps
        ]

    async def _opened(self, listing: Listing) -> Listing:
        """The listing with its own page read, so the web app can show every photo."""
        portal = next((p for p in self.portals if p.name == listing.portal), None)
        if listing.detailed or portal is None:
            return listing
        try:
            return self.listings.save(await portal.open(listing.model_copy(deep=True)))[0]
        except (Blocked, Broken, Gone):
            return listing

    @staticmethod
    def _card(row: dict, also_on: list[dict], drop: int) -> dict:
        listing = Listing.model_validate(row["listing"])
        return {
            **card(listing, Appraisal.model_validate(row["appraisal"])),
            "state": row["state"],
            "note": row["note"],
            "removed": row["removed_at"] is not None,
            "first_seen": row["first_seen"],
            "price_drop": drop,
            "also_on": also_on,  # the same home on other portals, or relisted
        }


def _steps_worth_offering(criterion: str, gaps: list[float]) -> tuple[str, list[dict]]:
    """The raises on offer for one limit, with how many homes each lets through (a step that lets through no more
    than the one before is not worth offering)."""
    unit, steps = RAISE_STEPS[criterion.split(":")[0]]
    offered, previous = [], 0
    for step in steps:
        homes = sum(gap <= step for gap in gaps)
        if homes > previous:
            offered.append({"raise_by": step, "homes": homes})
            previous = homes
    return unit, offered
