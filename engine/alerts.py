"""Store listing notifications and publish changes to subscribers."""

from engine.database import Database, now
from engine.events import EventBus


class Alerts:
    def __init__(self, db: Database, events: EventBus):
        self.db = db
        self.events = events

    def add(self, search_id: int, kind: str, message: str, listing_key: str | None = None) -> None:
        cursor = self.db.execute(
            "INSERT INTO alerts(search_id, listing_key, kind, message, created_at) VALUES(?, ?, ?, ?, ?)",
            (search_id, listing_key, kind, message, now()),
        )
        self.db.commit()
        alert = self.db.one("SELECT * FROM alerts WHERE id=?", (cursor.lastrowid,))
        self.events.publish("alert.new", alert)

    def recent(self, search_id: int | None = None, limit: int = 30) -> list[dict]:
        if search_id is None:
            return self.db.all("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
        return self.db.all("SELECT * FROM alerts WHERE search_id=? ORDER BY id DESC LIMIT ?", (search_id, limit))

    def unseen(self) -> dict[int, int]:
        rows = self.db.all("SELECT search_id, COUNT(*) AS n FROM alerts WHERE seen=0 GROUP BY search_id")
        return {row["search_id"]: row["n"] for row in rows}

    def mark_seen(self, search_id: int | None = None) -> None:
        if search_id is None:
            self.db.execute("UPDATE alerts SET seen=1 WHERE seen=0")
        else:
            self.db.execute("UPDATE alerts SET seen=1 WHERE seen=0 AND search_id=?", (search_id,))
        self.db.commit()
        self.events.publish("alert.seen", {"search_id": search_id})

    def list_alerts(self, search_id: int | None = None) -> dict:
        """Recent alerts (new matches, price drops), and how many are unseen per search."""
        return {"items": self.recent(search_id), "unseen": self.unseen()}
