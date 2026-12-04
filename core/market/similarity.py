"""Is this the same home? A comparison of two listings that runs entirely on this machine.

No assistant and no network: the text of the ads is turned into word-count vectors and compared by cosine, and the
facts (where, rent, size) are compared by how close they are. Every signal is a number from 0 to 1; the score is
their weighted mean over the signals both listings have.

Where the home is, its address and its rent are shared by every flat in a building, so on their own they cannot
tell two flats apart. A pair is only ever called "the same" with the text or the size agreeing as well.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from core.market.listing import MIN_SQFT, Listing
from core.places.geo import Point

# --- how it decides ------------------------------------------------------------------------------------------------

WEIGHTS = {"place": 0.30, "address": 0.20, "rent": 0.20, "text": 0.20, "size": 0.10, "bathrooms": 0.05}
DECISIVE = ("text", "size")  # signals that can tell two flats in one building apart
UNDECIDED_CAP = 0.85  # without one of them the score cannot reach "same"

MAX_KM = 0.6  # further apart than this, never the same home
MAX_RENT_GAP = 0.12  # a rent this far apart (as a share) is never the same home
CLOSE_KM, FAR_KM = 0.05, 0.5  # within CLOSE_KM the place signal is 1, beyond FAR_KM it is 0
SAME_RENT_GAP, FAR_RENT_GAP = 0.01, 0.08
SAME_SIZE_GAP, FAR_SIZE_GAP = 0.03, 0.15
TEXT_LOW, TEXT_HIGH = 0.30, 0.85  # the cosine of two ads of one home sits above TEXT_HIGH, of two homes below TEXT_LOW
MIN_TEXT_WORDS = 25

# --- words ---------------------------------------------------------------------------------------------------------

# Words every ad uses say nothing about which home it is.
FILLER = frozenset(
    """a an and are as at be by for from has have in is it its of on or that the this to was were will with you your
    property apartment flat house home bedroom bedrooms bed beds bathroom bathrooms rent let letting available
    london offers offer benefits benefit situated located comprises comprising features feature set within
    ideal perfect viewing viewings arrange contact please call""".split()
)
STREET_WORDS = {
    "rd": "road",
    "st": "street",
    "ave": "avenue",
    "sq": "square",
    "ln": "lane",
    "pl": "place",
    "gdns": "gardens",
    "ct": "court",
    "cres": "crescent",
    "dr": "drive",
    "terr": "terrace",
}


def words(text: str) -> list[str]:
    found = re.findall(r"[a-z0-9]+", text.lower())
    return [STREET_WORDS.get(word) or word for word in found if word not in FILLER]


def vector(tokens: list[str], pairs: bool = False) -> dict[str, float]:
    """Word counts, damped (a word said ten times is not ten times as telling), optionally with word pairs too."""
    counts = Counter(tokens)
    if pairs:
        counts.update(f"{a} {b}" for a, b in zip(tokens, tokens[1:]))
    return {term: 1 + math.log(count) for term, count in counts.items()}


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    dot = sum(weight * large.get(term, 0.0) for term, weight in small.items())
    norms = math.sqrt(sum(w * w for w in a.values())) * math.sqrt(sum(w * w for w in b.values()))
    return dot / norms if norms else 0.0


def ramp(value: float, full: float, zero: float) -> float:
    """1 up to `full`, 0 from `zero` on, a straight line between."""
    if value <= full:
        return 1.0
    if value >= zero:
        return 0.0
    return (zero - value) / (zero - full)


# --- what is compared ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Signature:
    """What a listing is reduced to for comparing."""

    point: Point | None
    rent: int | None
    bedrooms: int | None
    bathrooms: int | None
    size_sqft: int | None
    is_room: bool
    address: dict[str, float] = field(default_factory=dict)
    text: dict[str, float] = field(default_factory=dict)
    text_words: int = 0

    @classmethod
    def of(cls, listing: Listing) -> Signature:
        tokens = words(" ".join([listing.description, *listing.features]))
        size = listing.size_sqft if listing.size_sqft and listing.size_sqft >= MIN_SQFT else None
        return cls(
            point=listing.place.point,
            rent=listing.rent_pcm,
            bedrooms=listing.bedrooms,
            bathrooms=listing.bathrooms,
            size_sqft=size,
            is_room=listing.is_room,
            address=vector(words(listing.address)),
            text=vector(tokens, pairs=True),
            text_words=len(tokens),
        )


@dataclass(frozen=True)
class Comparison:
    score: float  # 0 to 1; 0 when something rules the pair out
    signals: dict[str, float]  # each signal that could be worked out, for explaining a match
    ruled_out: str = ""  # why, when the pair can't be the same home
    undecided: bool = False  # everything known agrees, but nothing known could tell two flats of a building apart


def compare(a: Signature, b: Signature) -> Comparison:
    """How likely two listings are the same home."""
    if a.is_room != b.is_room:
        return Comparison(0, {}, "a room and a whole home")
    if a.bedrooms is not None and b.bedrooms is not None and a.bedrooms != b.bedrooms:
        return Comparison(0, {}, "different number of bedrooms")
    km = a.point.km_to(b.point) if a.point and b.point else None
    if km is not None and km > MAX_KM:
        return Comparison(0, {}, "too far apart")
    rent_gap = abs(a.rent - b.rent) / max(a.rent, b.rent) if a.rent and b.rent else None
    if rent_gap is not None and rent_gap > MAX_RENT_GAP:
        return Comparison(0, {}, "rents too different")

    signals: dict[str, float] = {}
    if km is not None:
        signals["place"] = ramp(km, CLOSE_KM, FAR_KM)
    if a.address and b.address:
        signals["address"] = cosine(a.address, b.address)
    if rent_gap is not None:
        signals["rent"] = ramp(rent_gap, SAME_RENT_GAP, FAR_RENT_GAP)
    if a.text_words >= MIN_TEXT_WORDS and b.text_words >= MIN_TEXT_WORDS:
        signals["text"] = min(1.0, max(0.0, (cosine(a.text, b.text) - TEXT_LOW) / (TEXT_HIGH - TEXT_LOW)))
    if a.size_sqft and b.size_sqft:
        gap = abs(a.size_sqft - b.size_sqft) / max(a.size_sqft, b.size_sqft)
        signals["size"] = ramp(gap, SAME_SIZE_GAP, FAR_SIZE_GAP)
    if a.bathrooms is not None and b.bathrooms is not None:
        signals["bathrooms"] = 1.0 if a.bathrooms == b.bathrooms else 0.0

    if not signals:
        return Comparison(0, {}, "nothing to compare")
    total = sum(WEIGHTS[name] for name in signals)
    score = sum(WEIGHTS[name] * value for name, value in signals.items()) / total
    if not any(name in signals for name in DECISIVE):
        return Comparison(round(min(score, UNDECIDED_CAP), 4), signals, undecided=score >= UNDECIDED_CAP)
    return Comparison(round(score, 4), signals)
