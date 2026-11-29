"""SQLite persistence. All SQL lives here."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from yoyo import get_backend, read_migrations

from models import Listing

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()
        self.migrate()

    def migrate(self) -> None:
        """Apply any new .sql files from the migrations folder, using yoyo-migrations."""
        backend = get_backend(f"sqlite:///{self.path}")
        migrations = read_migrations(str(MIGRATIONS_DIR))
        with backend.lock():
            backend.apply_migrations(backend.to_apply(migrations))

    @contextmanager
    def tx(self) -> Generator[sqlite3.Connection]:
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            else:
                self.db.execute("COMMIT")

    def q(self, sql: str, args: tuple | list = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, args: tuple | list = ()) -> sqlite3.Row | None:
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def run(self, sql: str, args: tuple | list = ()) -> int:
        with self.lock:
            return self.db.execute(sql, args).lastrowid or 0

    def create_search(self, name: str, brief: str, draft: dict) -> int:
        t = now()
        return self.run(
            "INSERT INTO searches(name,brief,draft,created_at,updated_at) VALUES(?,?,?,?,?)",
            (name, brief, json.dumps(draft), t, t),
        )

    def get_search(self, sid: int) -> dict | None:
        r = self.one("SELECT * FROM searches WHERE id=?", (sid,))
        return self._search(r) if r else None

    def list_searches(self) -> list[dict]:
        return [self._search(r) for r in self.q("SELECT * FROM searches ORDER BY updated_at DESC")]

    @staticmethod
    def _search(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["draft"] = json.loads(d["draft"])
        d["criteria"] = json.loads(d["criteria"]) if d["criteria"] else None
        return d

    def save_draft(self, sid: int, brief: str, draft: dict, name: str | None = None) -> None:
        self.run(
            "UPDATE searches SET brief=?, draft=?, name=COALESCE(?,name), updated_at=? WHERE id=?",
            (brief, json.dumps(draft), name, now(), sid),
        )

    def commit_criteria(self, sid: int, criteria: dict, threshold: int | None = None) -> int:
        """Store a validated criteria set as the active one; bump the version if it changed."""
        with self.tx() as db:
            r = db.execute("SELECT criteria, version, threshold FROM searches WHERE id=?", (sid,)).fetchone()
            old = json.loads(r["criteria"]) if r["criteria"] else None
            version = r["version"]
            if old != criteria or (threshold is not None and threshold != r["threshold"]):
                version += 1
            db.execute(
                "UPDATE searches SET criteria=?, version=?, threshold=COALESCE(?,threshold), updated_at=? WHERE id=?",
                (json.dumps(criteria), version, threshold, now(), sid),
            )
            return version

    def delete_search(self, sid: int) -> None:
        self.run("DELETE FROM searches WHERE id=?", (sid,))

    def upsert_listing(self, listing: Listing) -> int | None:
        """Save the current listing and return its previous rent."""
        t = now()
        key = listing.key
        data = listing.model_dump_json()
        content_hash = hashlib.sha256(data.encode()).hexdigest()[:16]
        with self.tx() as db:
            old = db.execute("SELECT data FROM listings WHERE key=?", (key,)).fetchone()
            db.execute(
                """INSERT INTO listings(key,portal,source_id,data,content_hash,first_seen,last_seen)
                   VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET data=excluded.data,
                   content_hash=excluded.content_hash, last_seen=excluded.last_seen""",
                (key, listing.portal, listing.source_id, data, content_hash, t, t),
            )
            price = listing.price_pcm
            if price is not None:
                last = db.execute(
                    "SELECT price FROM price_history WHERE listing_key=? ORDER BY seen_at DESC, rowid DESC LIMIT 1",
                    (key,),
                ).fetchone()
                if not last or last["price"] != price:
                    db.execute("INSERT INTO price_history VALUES(?,?,?)", (key, price, t))
            return json.loads(old["data"]).get("price_pcm") if old else None

    def get_listing(self, key: str) -> dict | None:
        row = self.one("SELECT data FROM listings WHERE key=?", (key,))
        return json.loads(row["data"]) if row else None

    def price_history(self, key: str) -> list[dict]:
        return [
            dict(r)
            for r in self.q(
                "SELECT price, seen_at FROM price_history WHERE listing_key=? ORDER BY seen_at, rowid", (key,)
            )
        ]

    # ---- sightings ------------------------------------------------------
    def touch_sighting(self, sid: int, key: str) -> bool:
        """Record a sighting; returns True if first time for this search."""
        t = now()
        r = self.one("SELECT 1 FROM sightings WHERE search_id=? AND listing_key=?", (sid, key))
        if r:
            self.run(
                "UPDATE sightings SET last_seen=?, removed_at=NULL WHERE search_id=? AND listing_key=?", (t, sid, key)
            )
            return False
        self.run("INSERT INTO sightings(search_id,listing_key,first_seen,last_seen) VALUES(?,?,?,?)", (sid, key, t, t))
        return True

    def set_verdict(self, sid: int, key: str, verdict: str, score: float, detail: dict, eval_key: str) -> None:
        self.run(
            "UPDATE sightings SET verdict=?, score=?, detail=?, eval_key=? WHERE search_id=? AND listing_key=?",
            (verdict, score, json.dumps(detail), eval_key, sid, key),
        )

    def set_notified(self, sid: int, key: str, state: str) -> None:
        self.run("UPDATE sightings SET notified=? WHERE search_id=? AND listing_key=?", (state, sid, key))

    def mark_removed(self, sid: int, portal: str, seen_keys: set[str], started: str) -> int:
        """After a complete scan of `portal`, flag sightings not seen in it as removed."""
        rows = self.q(
            "SELECT listing_key FROM sightings "
            "WHERE search_id=? AND removed_at IS NULL AND listing_key LIKE ? AND last_seen<?",
            (sid, portal + ":%", started),
        )
        gone = [r["listing_key"] for r in rows if r["listing_key"] not in seen_keys]
        for k in gone:
            self.run("UPDATE sightings SET removed_at=? WHERE search_id=? AND listing_key=?", (now(), sid, k))
        return len(gone)

    def sightings_for(self, sid: int, key: str | None = None, *, saved_only: bool = False) -> list[dict]:
        sql = """SELECT s.*, l.data, COALESCE(f.state,'none') AS fb_state, COALESCE(f.note,'') AS fb_note
                 FROM sightings s JOIN listings l ON l.key=s.listing_key
                 LEFT JOIN feedback f ON f.search_id=s.search_id AND f.listing_key=s.listing_key
                 WHERE s.search_id=?"""
        params = [sid]
        if key is not None:
            sql += " AND s.listing_key=?"
            params.append(key)
        if saved_only:
            sql += " AND f.state='saved' AND s.verdict IS NOT NULL"
        return [
            {**row, "data": json.loads(row["data"]), "detail": json.loads(row["detail"]) if row["detail"] else None}
            for row in self.q(sql, params)
        ]

    def get_sighting(self, sid: int, key: str) -> dict | None:
        rows = self.sightings_for(sid, key)
        return rows[0] if rows else None

    def verdict_counts(self, sid: int) -> dict:
        rows = self.q(
            """SELECT s.verdict, COUNT(*) FROM sightings s
               LEFT JOIN feedback f USING(search_id, listing_key)
               WHERE s.search_id=? AND s.removed_at IS NULL AND s.verdict IS NOT NULL
               AND COALESCE(f.state,'none') != 'dismissed' GROUP BY s.verdict""",
            (sid,),
        )
        return {"match": 0, "maybe": 0, "reject": 0, **dict(rows)}

    def clear_results(self, sid: int) -> None:
        with self.tx() as db:
            db.execute("DELETE FROM sightings WHERE search_id=?", (sid,))
            db.execute("DELETE FROM notifications WHERE search_id=?", (sid,))
            db.execute("UPDATE watches SET baseline_done=0 WHERE search_id=?", (sid,))

    # ---- feedback -------------------------------------------------------
    def set_feedback(self, sid: int, key: str, state: str | None, note: str | None) -> dict:
        r = self.one("SELECT state, note FROM feedback WHERE search_id=? AND listing_key=?", (sid, key))
        cur_state = r["state"] if r else "none"
        cur_note = r["note"] if r else ""
        self.run(
            "INSERT INTO feedback(search_id,listing_key,state,note,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(search_id,listing_key) DO UPDATE SET "
            "state=excluded.state, note=excluded.note, updated_at=excluded.updated_at",
            (sid, key, state if state is not None else cur_state, note if note is not None else cur_note, now()),
        )
        return {"state": state if state is not None else cur_state, "note": note if note is not None else cur_note}

    def create_run(self, sid: int, trigger: str) -> int:
        return self.run(
            "INSERT INTO runs(search_id,status,trigger,started_at) VALUES(?,?,?,?)", (sid, "running", trigger, now())
        )

    def update_run(
        self,
        rid: int,
        status: str | None = None,
        progress: dict | None = None,
        error: str | None = None,
        finished: bool = False,
    ) -> None:
        self.run(
            """UPDATE runs SET status=COALESCE(?,status), progress=COALESCE(?,progress),
               error=COALESCE(?,error), finished_at=COALESCE(?,finished_at) WHERE id=?""",
            (status, json.dumps(progress) if progress is not None else None, error, now() if finished else None, rid),
        )

    def get_run(self, rid: int) -> dict | None:
        r = self.one("SELECT * FROM runs WHERE id=?", (rid,))
        return self._run(r) if r else None

    def latest_run(self, sid: int) -> dict | None:
        r = self.one("SELECT * FROM runs WHERE search_id=? ORDER BY id DESC LIMIT 1", (sid,))
        return self._run(r) if r else None

    @staticmethod
    def _run(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["progress"] = json.loads(d["progress"])
        return d

    def mark_interrupted(self) -> int:
        with self.lock:
            cur = self.db.execute(
                "UPDATE runs SET status='interrupted', finished_at=?, error='Server restarted during run' "
                "WHERE status='running'",
                (now(),),
            )
            return cur.rowcount

    # ---- watches --------------------------------------------------------
    def get_watch(self, sid: int) -> dict | None:
        r = self.one("SELECT * FROM watches WHERE search_id=?", (sid,))
        return dict(r) if r else None

    def list_watches(self) -> list[dict]:
        return [dict(r) for r in self.q("SELECT * FROM watches")]

    def put_watch(self, sid: int, interval: int, start: str | None, end: str | None, next_run: str) -> None:
        self.run(
            "INSERT INTO watches(search_id,interval_minutes,active_start,active_end,enabled,next_run) "
            "VALUES(?,?,?,?,1,?) "
            "ON CONFLICT(search_id) DO UPDATE SET interval_minutes=excluded.interval_minutes, "
            "active_start=excluded.active_start, active_end=excluded.active_end, enabled=1, "
            "next_run=excluded.next_run",
            (sid, interval, start, end, next_run),
        )

    def update_watch(self, sid: int, **fields: Any) -> None:
        if not fields:
            return
        cols = ",".join(f"{k}=?" for k in fields)
        self.run(f"UPDATE watches SET {cols} WHERE search_id=?", (*fields.values(), sid))

    def delete_watch(self, sid: int) -> None:
        self.run("DELETE FROM watches WHERE search_id=?", (sid,))

    def add_notification(self, sid: int, key: str | None, kind: str, message: str) -> int:
        return self.run(
            "INSERT INTO notifications(search_id,listing_key,kind,message,created_at) VALUES(?,?,?,?,?)",
            (sid, key, kind, message, now()),
        )

    def notifications(self, sid: int, limit: int = 20) -> list[dict]:
        return [
            dict(r)
            for r in self.q("SELECT * FROM notifications WHERE search_id=? ORDER BY id DESC LIMIT ?", (sid, limit))
        ]

    def geo_get(self, query: str) -> dict | None:
        r = self.one("SELECT * FROM geocache WHERE query=?", (query,))
        return dict(r) if r else None

    def geo_put(self, query: str, lat: float | None, lon: float | None, status: str, precision: str = "area") -> None:
        self.run(
            "INSERT OR REPLACE INTO geocache(query, lat, lon, status, ts, precision) VALUES(?,?,?,?,?,?)",
            (query, lat, lon, status, now(), precision),
        )

    def llm_get(self, key: str) -> Any | None:
        r = self.one("SELECT value FROM llm_cache WHERE key=?", (key,))
        return json.loads(r["value"]) if r else None

    def llm_put(self, key: str, value: Any) -> None:
        self.run("INSERT OR REPLACE INTO llm_cache VALUES(?,?,?)", (key, json.dumps(value), now()))

    # ---- settings -------------------------------------------------------
    def get_setting(self, key: str) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        self.run("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, value))
