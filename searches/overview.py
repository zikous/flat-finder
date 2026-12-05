"""Present saved searches with their recent activity."""

from __future__ import annotations

from dataclasses import dataclass

from engine.queue import Jobs
from engine.watches import Watcher
from ranking.appraisals import Appraisals
from searches.answers import open_questions
from searches.saved import Search


@dataclass
class SearchOverview:
    jobs: Jobs
    watcher: Watcher
    appraisals: Appraisals

    def present(self, search: Search, unseen: dict[int, int]) -> dict:
        latest = self.jobs.latest(f"hunt:{search.id}")
        return {
            **search.model_dump(),
            # What is still missing, worked out fresh: the form marks these fields.
            "questions": [q.model_dump() for q in open_questions(search.draft, search.questions)],
            "ready": search.ready,
            "counts": self.appraisals.counts(search.id),
            "watch": self.watcher.get(search.id),
            "unseen_alerts": unseen.get(search.id, 0),
            "hunt": latest.model_dump() if latest else None,
        }
