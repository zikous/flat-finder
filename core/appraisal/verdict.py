"""From criterion judgements to one appraisal: a score, a verdict, and the reasons in plain English."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from core.appraisal.reading import PhotoNote, Reading
from core.wishlist.criteria import Criterion, Judgement, weight_of

Verdict = Literal["match", "maybe", "reject"]
NOT_CHECKED = "Not checked: other homes looked better, so the assistant's time went to them"


class Part(BaseModel):
    """One group of the score (price, location, wishes...), for the breakdown in the web app."""

    group: str
    value: float
    weight: float
    confidence: float


class Appraisal(BaseModel):
    verdict: Verdict
    score: float
    headline: str
    judgements: list[Judgement]
    parts: list[Part] = []
    reasons: list[str] = []
    caveats: list[str] = []
    risks: list[str] = []
    photo_notes: list[PhotoNote] = []
    condition: str = "unknown"
    complete: bool = True  # every criterion was checked


def appraise(
    criteria: list[Criterion],
    judgements: dict[str, Judgement],
    reading: Reading | None,
    threshold: int,
    complete: bool,
) -> Appraisal:
    ordered = [judgements[c.id] for c in criteria if c.id in judgements]
    weights = {c.id: weight_of(c) for c in criteria}

    total_weight = sum(weights[j.criterion] for j in ordered) or 1
    trusted = sum(weights[j.criterion] * j.confidence for j in ordered)
    raw = sum(weights[j.criterion] * j.value * j.confidence for j in ordered) / trusted if trusted else 50
    sureness = trusted / total_weight
    score = round(raw * sureness + 50 * (1 - sureness), 1)  # little evidence pulls a score towards 50

    failed = [j for j in ordered if j.outcome == "fail" and j.hard]
    stretched = [j for j in ordered if j.outcome == "stretch"]
    unsure_musts = [j for j in ordered if j.hard and j.group == "wishes" and j.outcome == "unknown"]

    caveats = [f"{j.reason}" for j in stretched]
    caveats += [f"Could not confirm: {j.label}" for j in unsure_musts]
    if not complete:
        caveats.append(NOT_CHECKED)
    approximate = [j for j in ordered if j.group == "location" and 0 < j.confidence < 0.8]
    if approximate:
        caveats.append("Location is approximate (only the area is known, not the exact address)")

    if failed:
        verdict: Verdict = "reject"
        reasons = [j.reason for j in failed]
    elif score >= threshold and not stretched and not unsure_musts and complete:
        verdict = "match"
        reasons = _good_points(ordered)
    elif score >= 50:
        verdict = "maybe"
        reasons = _good_points(ordered)
    else:
        verdict = "reject"
        reasons = [f"Scored {score:.0f}/100: not a good fit"]

    return Appraisal(
        verdict=verdict,
        score=score,
        headline=_headline(verdict, reasons, ordered),
        judgements=ordered,
        parts=_parts(ordered, weights),
        reasons=reasons,
        caveats=caveats,
        risks=reading.risks if reading else [],
        photo_notes=reading.photo_notes if reading else [],
        condition=reading.condition if reading else "unknown",
        complete=complete,
    )


def _good_points(judgements: list[Judgement]) -> list[str]:
    met = [j for j in judgements if j.group == "wishes" and j.outcome == "pass" and j.value >= 100]
    points = [f"{j.label}: {j.evidence}" if j.evidence else j.label for j in met]
    points += [j.reason for j in judgements if j.group in ("location", "price") and j.outcome == "pass"]
    return points or ["Fits your budget and requirements"]


def _headline(verdict: Verdict, reasons: list[str], judgements: list[Judgement]) -> str:
    if verdict == "reject":
        return reasons[0] if reasons else "Not a good fit"
    met = next((j for j in judgements if j.group == "wishes" and j.outcome == "pass" and j.value >= 100), None)
    if met:
        return f"{met.label}: “{met.evidence}”" if met.evidence else f"{met.label}: yes"
    location = next((j for j in judgements if j.group == "location" and j.outcome == "pass"), None)
    if location:
        return location.reason
    return reasons[0] if reasons else "Fits your budget"


def _parts(judgements: list[Judgement], weights: dict[str, float]) -> list[Part]:
    parts = []
    for group in ("price", "location", "wishes", "freshness", "size"):
        members = [j for j in judgements if j.group == group]
        weight = sum(weights[j.criterion] for j in members)
        if not members or not weight:
            continue
        trusted = sum(weights[j.criterion] * j.confidence for j in members)
        value = sum(weights[j.criterion] * j.value * j.confidence for j in members) / trusted if trusted else 50
        parts.append(
            Part(group=group, value=round(value, 1), weight=round(weight, 1), confidence=round(trusted / weight, 2))
        )
    return parts
