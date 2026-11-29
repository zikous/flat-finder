"""The rental portals we read, one module per site."""

from .base import ScanResult, Source
from .onthemarket import OnTheMarket
from .rightmove import Rightmove
from .spareroom import SpareRoom
from .zoopla import Zoopla

__all__ = ["OnTheMarket", "Rightmove", "ScanResult", "Source", "SpareRoom", "Zoopla"]
