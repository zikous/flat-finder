"""Countries: everything that depends on where in the world the homes are.

A `Country` bundles the services that are specific to one place: the map data (`Geo`), the journey planner
(`Travel`) and the property portals. The rest of the app only knows these interfaces, the way it only knows
`Tool` for Claude and Codex. To support another country, add a package here with its own `Country` subclass
and register it in countries(). Each saved search selects its providers by country code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache

from core.market.portal import Portal
from core.places.geo import Geo
from core.places.travel import Travel
from infra.db import Database
from infra.http import SmartClient


class Country(ABC):
    code = ""  # ISO 3166-1 alpha-2, lower case
    name = ""  # as it reads in a sentence: "homes to rent in {name}"
    currency = ""  # ISO 4217, e.g. "GBP"
    symbol = ""  # shown next to amounts and in the budget fields
    locale = "en-GB"  # how dates and numbers are written
    place_hint = "A place, station, street or postcode"  # placeholder of the place box
    example_brief = ""  # shown as the example on the home page

    coverage = ""
    map_attributions: tuple[str, ...] = ()
    map_center = (0, 0)
    map_zoom = 2

    def money(self, amount: float) -> str:
        """An amount the way this country writes it. Override when the symbol goes after the number."""
        return f"{self.symbol}{round(amount):,}"

    def info(self, portals: list[Portal]) -> dict:
        """What the web app needs to know to speak this country's language."""
        return {
            "code": self.code,
            "name": self.name,
            "currency": self.currency,
            "symbol": self.symbol,
            "coverage": self.coverage,
            "map_center": self.map_center,
            "map_attributions": self.map_attributions,
            "map_zoom": self.map_zoom,
            "locale": self.locale,
            "place_hint": self.place_hint,
            "example_brief": self.example_brief,
            "portals": [{"name": portal.name, "label": portal.label} for portal in portals],
        }

    @abstractmethod
    def geo(self, http: SmartClient, db: Database) -> Geo:
        """Finding places, outlines and the areas a portal is searched by."""

    @abstractmethod
    def travel(self, http: SmartClient) -> Travel:
        """Journey times and reachable areas."""

    @abstractmethod
    def portals(self, http: SmartClient) -> list[Portal]:
        """The property portals that list homes to rent here."""


@lru_cache
def countries() -> dict[str, Country]:
    from core.countries.uk import UnitedKingdom  # imported late: each country imports from the core
    from core.countries.us import UnitedStates

    return {country.code: country for country in (UnitedKingdom(), UnitedStates())}


class OutsideCountry(Exception):
    """The renter asked for homes somewhere this setup doesn't search."""


def outside_message(where: str, active: Country) -> str:
    supported = ", ".join(country.name for country in countries().values())
    return f"This search is for {active.name}. For {where}, choose a new search country. Supported: {supported}."


def get_country(code: str) -> Country:
    known = countries().get(code.lower())
    if known is None:
        raise ValueError(f"Unknown country '{code}'. Available: {', '.join(countries())}")
    return known
