from __future__ import annotations

from .base import ScanResult, Source
from .onthemarket import OnTheMarket
from .rightmove import Rightmove
from .spareroom import SpareRoom
from .zoopla import Zoopla


def all_sources() -> list[Source]:
    return [Rightmove(), OnTheMarket(), Zoopla(), SpareRoom()]


__all__ = ["ScanResult", "Source", "all_sources"]
