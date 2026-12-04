from core.countries import Country
from core.countries.us.dahlia import Dahlia
from core.countries.us.geo import UsGeo
from core.places.transitous import Transitous


class UnitedStates(Country):
    code = "us"
    name = "the United States"
    currency = "USD"
    symbol = "$"
    locale = "en-US"
    place_hint = "A place, station, street or ZIP code"
    example_brief = "Up to $2,400 a month, one bedroom near the Mission District, San Francisco"
    coverage = "US listing coverage currently includes San Francisco income-restricted apartments only."
    map_attributions = ('ZIP data © <a href="https://www.geonames.org/">GeoNames</a>',)
    map_center = (-122.43, 37.76)
    map_zoom = 11

    def geo(self, http, db):
        return UsGeo(http, db)

    def travel(self, http):
        return Transitous(http, timezone="America/Los_Angeles")

    def portals(self, http):
        return [Dahlia(http)]
