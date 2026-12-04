"""Where each search's appraisals are kept, and the result lists read from them."""

from __future__ import annotations

import json
from typing import Literal

from core.appraisal.verdict import Appraisal
from core.market.listing import Listing
from infra.db import Database, now

Sort = Literal["score", "price", "newest"]
VERDICT_RANK = "CASE a.verdict WHEN 'match' THEN 0 WHEN 'maybe' THEN 1 ELSE 2 END"


class Appraisals:
    def __init__(self, db: Database):
        self.db = db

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

    def mark_removed(self, search_id: int, portal: str, before: str) -> int:
        """Listings of a fully scanned portal that this hunt did not see again have been taken down."""
        cursor = self.db.execute(
            """UPDATE appraisals SET removed_at=? WHERE search_id=? AND removed_at IS NULL AND last_seen < ?
               AND listing_key LIKE ?""",
            (now(), search_id, before, f"{portal}:%"),
        )
        return cursor.rowcount

    def counts(self, search_id: int) -> dict[str, int]:
        rows = self.db.all(
            """SELECT a.verdict, COUNT(*) AS n FROM appraisals a
               LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key
               WHERE a.search_id=? AND a.removed_at IS NULL AND COALESCE(f.state, 'none') != 'dismissed'
               GROUP BY a.verdict""",
            (search_id,),
        )
        counts = {"match": 0, "maybe": 0, "reject": 0}
        counts.update({row["verdict"]: row["n"] for row in rows})
        return counts

    def results(
        self,
        search_id: int,
        verdicts: list[str],
        sort: Sort = "score",
        saved_only: bool = False,
        include_dismissed: bool = False,
        include_removed: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        where = ["a.search_id=?", f"a.verdict IN ({','.join('?' * len(verdicts))})"]
        params: list = [search_id, *verdicts]
        if saved_only:
            where.append("f.state='saved'")
        elif not include_dismissed:
            where.append("COALESCE(f.state, 'none') != 'dismissed'")
        if not include_removed:
            where.append("a.removed_at IS NULL")
        order = {
            "score": f"{VERDICT_RANK}, a.score DESC",
            "price": "json_extract(l.data, '$.rent_pcm') ASC",
            "newest": "a.first_seen DESC",
        }[sort]
        rows = self.db.all(
            f"""SELECT a.listing_key, a.verdict, a.score, a.data AS appraisal, a.first_seen, a.removed_at,
                       l.data AS listing, COALESCE(f.state, 'none') AS state, COALESCE(f.note, '') AS note
                FROM appraisals a JOIN listings l ON l.key=a.listing_key
                LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key
                WHERE {" AND ".join(where)} ORDER BY {order} LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return [_decoded(row) for row in rows]

    def one(self, search_id: int, key: str) -> dict | None:
        row = self.db.one(
            """SELECT a.listing_key, a.verdict, a.score, a.data AS appraisal, a.first_seen, a.removed_at,
                      l.data AS listing, COALESCE(f.state, 'none') AS state, COALESCE(f.note, '') AS note
               FROM appraisals a JOIN listings l ON l.key=a.listing_key
               LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key
               WHERE a.search_id=? AND a.listing_key=?""",
            (search_id, key),
        )
        return _decoded(row) if row else None

    # --- the renter's own choices --------------------------------------------------------------------------------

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

    def shortlist(self, country: str) -> list[dict]:
        rows = self.db.all(
            """SELECT a.search_id, s.name AS search_name, a.listing_key, a.verdict, a.score, a.data AS appraisal,
                      a.first_seen, a.removed_at, l.data AS listing, f.state, f.note
               FROM feedback f JOIN appraisals a ON a.search_id=f.search_id AND a.listing_key=f.listing_key
               JOIN listings l ON l.key=f.listing_key JOIN searches s ON s.id=f.search_id
               WHERE f.state='saved' AND s.country=? ORDER BY f.updated_at DESC""",
            (country,),
        )
        return [_decoded(row) for row in rows]


def _decoded(row: dict) -> dict:
    row = dict(row)
    row["appraisal"] = json.loads(row["appraisal"])
    row["listing"] = json.loads(row["listing"])
    return row
