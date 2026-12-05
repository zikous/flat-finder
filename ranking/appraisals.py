"""Where each search's appraisals are kept, and the result lists read from them."""

from __future__ import annotations

import json
from typing import Literal

from homes.listings import Listing
from ranking.verdict import Appraisal
from storage.database import Database, now

# How much a limit can be raised in one click, per kind of limit: its unit, then the steps on offer.
# The budget's unit is the search's currency symbol, filled in by `near_misses`.
RAISE_STEPS = {"budget": ("", (50, 100, 200)), "commute": ("min", (5, 10, 15)), "near": ("km", (0.5, 1, 2))}
Sort = Literal["score", "price", "newest"]


def _rank(alias: str) -> str:
    return f"CASE {alias}.verdict WHEN 'match' THEN 0 WHEN 'maybe' THEN 1 ELSE 2 END"


VERDICT_RANK = _rank("a")
# A listing that is a copy of one this search also has is not listed twice: the original stands for it as long as it
# is still up and at least as good, and a home the renter dismissed stays dismissed when it turns up again.
COPY_SHOWN_ELSEWHERE = f"""NOT EXISTS (
    SELECT 1 FROM listing_matches m
    JOIN appraisals o ON o.search_id=a.search_id AND o.listing_key=m.original_key
    LEFT JOIN feedback g ON g.search_id=o.search_id AND g.listing_key=o.listing_key
    WHERE m.listing_key=a.listing_key
      AND (g.state='dismissed' OR (o.removed_at IS NULL AND {_rank("o")} <= {VERDICT_RANK})))"""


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

    def counts(self, search_id: int) -> dict[str, int]:
        rows = self.db.all(
            f"""SELECT a.verdict, COUNT(*) AS n FROM appraisals a
               LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key
               WHERE a.search_id=? AND a.removed_at IS NULL AND COALESCE(f.state, 'none') != 'dismissed'
               AND {COPY_SHOWN_ELSEWHERE}
               GROUP BY a.verdict""",
            (search_id,),
        )
        counts = {"match": 0, "maybe": 0, "reject": 0}
        counts.update({row["verdict"]: row["n"] for row in rows})
        return counts

    def near_misses(self, search_id: int, currency: str = "£") -> list[dict]:
        """Refused homes that failed one limit only, as far as they were checked, grouped by that limit: how many
        would stop failing it for each small raise (cheaper to learn than hunting again with a guess)."""
        rows = self.db.all(
            f"""SELECT a.data FROM appraisals a
               LEFT JOIN feedback f ON f.search_id=a.search_id AND f.listing_key=a.listing_key
               WHERE a.search_id=? AND a.verdict='reject' AND a.removed_at IS NULL
               AND COALESCE(f.state, 'none') != 'dismissed' AND {COPY_SHOWN_ELSEWHERE}""",
            (search_id,),
        )
        gaps: dict[str, list[float]] = {}
        labels: dict[str, str] = {}
        for row in rows:
            fails = [j for j in json.loads(row["data"])["judgements"] if j["outcome"] == "fail"]
            if len(fails) == 1 and fails[0].get("raise_by") is not None:
                gaps.setdefault(fails[0]["criterion"], []).append(fails[0]["raise_by"])
                labels[fails[0]["criterion"]] = fails[0]["label"]
        misses = []
        for criterion, found in gaps.items():
            unit, steps = RAISE_STEPS[criterion.split(":")[0]]
            unit = unit or currency
            options, previous = [], 0
            for step in steps:
                homes = sum(gap <= step for gap in found)
                if homes > previous:  # a step that lets no more through than the one before is not worth offering
                    options.append((step, homes))
                    previous = homes
            if options:
                misses.append(
                    {
                        "criterion": criterion,
                        "label": labels[criterion],
                        "unit": unit,
                        "steps": [{"raise_by": step, "homes": homes} for step, homes in options],
                    }
                )
        return sorted(misses, key=lambda miss: -miss["steps"][-1]["homes"])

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
        where = ["a.search_id=?", f"a.verdict IN ({','.join('?' * len(verdicts))})", COPY_SHOWN_ELSEWHERE]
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

    def shortlist(self) -> list[dict]:
        rows = self.db.all(
            """SELECT a.search_id, s.name AS search_name, a.listing_key, a.verdict, a.score, a.data AS appraisal,
                      a.first_seen, a.removed_at, l.data AS listing, f.state, f.note
               FROM feedback f JOIN appraisals a ON a.search_id=f.search_id AND a.listing_key=f.listing_key
               JOIN listings l ON l.key=f.listing_key JOIN searches s ON s.id=f.search_id
               WHERE f.state='saved' ORDER BY f.updated_at DESC"""
        )
        return [_decoded(row) for row in rows]


def _decoded(row: dict) -> dict:
    row = dict(row)
    row["appraisal"] = json.loads(row["appraisal"])
    row["listing"] = json.loads(row["listing"])
    return row
