"""The United Kingdom: postcodes.io, OpenStreetMap and ONS for the map, Transitous for journeys, and the three big
rental portals."""

from core.countries import Country
from core.countries.uk.geo import UkGeo
from core.countries.uk.onthemarket import OnTheMarket
from core.countries.uk.rightmove import Rightmove
from core.countries.uk.spareroom import SpareRoom
from core.places.transitous import Transitous


class UnitedKingdom(Country):
    code = "gb"
    name = "the UK"  # written into sentences: "homes to rent in the UK"
    map_center = (-1.9, 52.5)
    map_zoom = 5.5
    currency = "GBP"
    symbol = "£"
    locale = "en-GB"
    place_hint = "A place, station, street or postcode"
    example_brief = (
        "Up to £2,000 a month, 1 bedroom, under 30 minutes by public transport to King's Cross, with a balcony"
    )

    def geo(self, http, db):
        return UkGeo(http, db)

    def travel(self, http):
        return Transitous(http)

    def portals(self, http):
        return [Rightmove(http), OnTheMarket(http), SpareRoom(http)]
