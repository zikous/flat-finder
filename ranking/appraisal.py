"""What an appraisal is: the judgements made on one listing, and the score and verdict they add up to.

A `Scorecard` collects the judgements while a listing is being worked on. At any moment it can say what the
listing is already sure to score (`low`) and the most it could still reach (`high`), which is how the appraiser
decides whether more work on it is worth doing. When the work stops, `appraise` turns it into an `Appraisal`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from ranking.reading import PhotoNote, Reading

if TYPE_CHECKING:
    from ranking.criteria import Criterion
    from ranking.dossier import Dossier

# pass; stretch: a limit slightly over; miss: a nice-to-have the home lacks; fail: a requirement it breaks; unknown
Outcome = Literal["pass", "stretch", "miss", "fail", "unknown"]
Group = Literal["price", "location", "look", "wishes", "freshness", "size", "filters"]
Verdict = Literal["match", "maybe", "reject"]

SHOWN_GROUPS = ("price", "location", "look", "wishes", "freshness", "size")  # the groups of the score breakdown
APPROXIMATE = 0.8  # a location judged with less confidence than this is only roughly known
NOT_CHECKED = "Not checked: other homes looked better, so the assistant's time went to them"


class Judgement(BaseModel):
    """What one criterion made of one listing."""

    criterion: str
    label: str
    group: Group
    outcome: Outcome
    value: float = 0  # 0-100
    confidence: float = 1
    reason: str = ""
    evidence: str = ""
    photo: int | None = None
    hard: bool = False  # a failure rules the listing out
    raise_by: float | None = None  # a failed limit: how much more it would take for this home to stop failing


class Part(BaseModel):
    """One group of the score (price, location, wishes...), for the breakdown in the web app."""

    group: str
    value: float
    weight: float
    confidence: float


class Appraisal(BaseModel):
    verdict: Verdict
    score: float
    judgements: list[Judgement]
    parts: list[Part] = []
    caveats: list[str] = []
    risks: list[str] = []
    photo_notes: list[PhotoNote] = []
    complete: bool = True  # every criterion was checked


class Scorecard:
    def __init__(self, criteria: list[Criterion]):
        self.criteria = criteria
        self.judgements: dict[str, Judgement] = {}
        self._total = sum(c.weight for c in criteria) or 1

    def judged(self, criterion: Criterion) -> bool:
        return criterion.id in self.judgements

    def add(self, criterion: Criterion, judgement: Judgement) -> None:
        self.judgements[criterion.id] = judgement

    @property
    def undecided(self) -> list[Criterion]:
        return [c for c in self.criteria if not self.judged(c)]

    @property
    def ruled_out(self) -> bool:
        return any(j.outcome == "fail" and j.hard for j in self.judgements.values())

    @property
    def low(self) -> float:
        """The score it is sure of: what is judged already, and nothing for the rest."""
        return sum(self.judgements[c.id].value * c.weight for c in self.criteria if self.judged(c)) / self._total

    def high(self, dossier: Dossier) -> float:
        """The score it could still reach: what is judged already, and the best case for the rest."""
        best = (
            (self.judgements[c.id].value if self.judged(c) else c.best_case(dossier)) * c.weight for c in self.criteria
        )
        return sum(best) / self._total

    def appraise(self, threshold: int, reading: Reading | None, given_up: bool = False) -> Appraisal:
        """`given_up`: work on it stopped before every criterion was checked."""
        complete = self.ruled_out or (not given_up and not self.undecided)
        judgements = dict(self.judgements)
        if not self.ruled_out:
            for criterion in self.undecided:
                judgements[criterion.id] = criterion.judgement("unknown", 50, "Not checked", confidence=0)
        ordered = [judgements[c.id] for c in self.criteria if c.id in judgements]
        weights = {c.id: c.weight for c in self.criteria}

        score = _score(ordered, weights)
        stretched = [j for j in ordered if j.outcome == "stretch"]
        unconfirmed = [j for j in ordered if j.hard and j.group == "wishes" and j.outcome == "unknown"]
        caveats = [j.reason for j in stretched] + [f"Could not confirm: {j.label}" for j in unconfirmed]
        if not complete:
            caveats.append(NOT_CHECKED)
        if any(j.group == "location" and 0 < j.confidence < APPROXIMATE for j in ordered):
            caveats.append("Location is approximate (only the area is known, not the exact address)")

        if self.ruled_out or score < 50:
            verdict: Verdict = "reject"
        elif score >= threshold and complete and not stretched and not unconfirmed:
            verdict = "match"
        else:
            verdict = "maybe"
        return Appraisal(
            verdict=verdict,
            score=score,
            judgements=ordered,
            parts=_parts(ordered, weights),
            caveats=caveats,
            risks=reading.risks if reading else [],
            photo_notes=reading.photo_notes if reading else [],
            complete=complete,
        )


def _trust(judgements: list[Judgement], weights: dict[str, float]) -> tuple[float, float]:
    """The weight of the judgements, and the part of it the evidence backs."""
    weight = sum(weights[j.criterion] for j in judgements)
    return weight, sum(weights[j.criterion] * j.confidence for j in judgements)


def _average(judgements: list[Judgement], weights: dict[str, float]) -> float:
    """The average value, each counting by its weight and by how sure it is."""
    _, backed = _trust(judgements, weights)
    return sum(weights[j.criterion] * j.value * j.confidence for j in judgements) / backed if backed else 50


def _score(judgements: list[Judgement], weights: dict[str, float]) -> float:
    """Little evidence pulls the score towards 50."""
    weight, backed = _trust(judgements, weights)
    sureness = backed / weight if weight else 0
    return round(_average(judgements, weights) * sureness + 50 * (1 - sureness), 1)


def _parts(judgements: list[Judgement], weights: dict[str, float]) -> list[Part]:
    parts = []
    for group in SHOWN_GROUPS:
        members = [j for j in judgements if j.group == group]
        weight, backed = _trust(members, weights)
        if weight:
            value = round(_average(members, weights), 1)
            parts.append(Part(group=group, value=value, weight=round(weight, 1), confidence=round(backed / weight, 2)))
    return parts
