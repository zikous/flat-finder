"""A saved search: the renter's brief, the wishlist built from it, and the questions still open."""

from __future__ import annotations

import json

from pydantic import BaseModel

from core.wishlist.wishlist import Question, Wishlist
from infra.db import Database, now


class Search(BaseModel):
    id: int
    name: str
    brief: str = ""
    draft: Wishlist  # being edited
    wishlist: Wishlist | None = None  # the last version that could be hunted with
    questions: list[Question] = []
    summary: str = ""
    country: str = "gb"  # the country it was made for (see core/countries)
    threshold: int = 70
    version: int = 0
    created_at: str = ""
    updated_at: str = ""

    @property
    def ready(self) -> bool:
        return self.wishlist is not None


class NotFound(Exception):
    pass


class Incompatible(Exception):
    """The search was made for another country than the one this setup works in."""


class Searches:
    def __init__(self, db: Database):
        self.db = db

    def _from_row(self, row: dict) -> Search:
        return Search(
            id=row["id"],
            name=row["name"],
            brief=row["brief"],
            draft=Wishlist.model_validate_json(row["draft"]),
            wishlist=Wishlist.model_validate_json(row["wishlist"]) if row["wishlist"] else None,
            questions=[Question.model_validate(q) for q in json.loads(row["questions"])],
            summary=row["summary"],
            country=row["country"],
            threshold=row["threshold"],
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get(self, search_id: int) -> Search:
        row = self.db.one("SELECT * FROM searches WHERE id=?", (search_id,))
        if not row:
            raise NotFound(f"Search {search_id} does not exist")
        return self._from_row(row)

    def all(self) -> list[Search]:
        return [self._from_row(row) for row in self.db.all("SELECT * FROM searches ORDER BY updated_at DESC")]

    def create(self, name: str, brief: str = "", country: str = "gb") -> Search:
        t = now()
        cursor = self.db.execute(
            "INSERT INTO searches(name, brief, draft, country, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
            (name, brief, Wishlist().model_dump_json(), country, t, t),
        )
        self.db.commit()
        return self.get(cursor.lastrowid)

    def save(self, search: Search) -> Search:
        """Store the draft; when it is ready to hunt with, it also becomes the active wishlist (new version)."""
        if search.draft.ready():
            if search.wishlist is None or search.wishlist != search.draft:
                search.version += 1
            search.wishlist = search.draft.model_copy(deep=True)
        search.updated_at = now()
        self.db.execute(
            """UPDATE searches SET name=?, brief=?, draft=?, wishlist=?, questions=?, summary=?, threshold=?,
               version=?, updated_at=? WHERE id=?""",
            (
                search.name,
                search.brief,
                search.draft.model_dump_json(),
                search.wishlist.model_dump_json() if search.wishlist else None,
                json.dumps([q.model_dump() for q in search.questions]),
                search.summary,
                search.threshold,
                search.version,
                search.updated_at,
                search.id,
            ),
        )
        self.db.commit()
        return search

    def delete(self, search_id: int) -> None:
        self.get(search_id)
        self.db.execute("DELETE FROM searches WHERE id=?", (search_id,))
        self.db.commit()
