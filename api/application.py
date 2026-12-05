"""Build the shared services and manage their lifetime."""

from __future__ import annotations

from pathlib import Path

from assistants.service import Assistant
from fetching.client import SmartClient
from homes.duplicates import Duplicates
from homes.gallery import Gallery
from homes.listings import Listings
from hunt.alerts import Alerts
from hunt.jobs import HuntJobs
from hunt.queue import Jobs
from hunt.run import Hunter
from hunt.sources.aya import Aya
from hunt.sources.ohana import Ohana
from hunt.sources.onthemarket import OnTheMarket
from hunt.sources.portal import Portal
from hunt.sources.rightmove import Rightmove
from hunt.sources.roomi import Roomi
from hunt.sources.roomrs import Roomrs
from hunt.sources.spareroom import SpareRoom
from hunt.sources.streeteasy import StreetEasy
from hunt.watches import Watcher
from live.events import EventBus
from places.geo import Geo
from places.travel import Travel
from places.wishlist import WishlistLocations
from ranking.appraisals import Appraisals
from ranking.reading import Reader
from ranking.results import Results
from searches.brief import Interview
from searches.editor import SearchEditor
from searches.overview import SearchOverview
from searches.saved import Searches
from storage.database import Database


class Application:
    def __init__(self, data: Path):
        self.db = Database(data / "finder.db")
        self.events = EventBus()
        self.http = SmartClient(data / "http-cache")
        self.assistant = Assistant(self.db, self.events)
        geo = Geo(self.http, self.db)
        travel = Travel(self.http)
        self.places = WishlistLocations(geo, travel)
        listings = Listings(self.db)
        self.duplicates = Duplicates(self.db)
        listings.observe(self.duplicates.observe)
        portals: list[Portal] = [
            Rightmove(self.http),
            OnTheMarket(self.http),
            SpareRoom(self.http),
            StreetEasy(self.http),
            Roomrs(self.http),
            Aya(self.http),
            Ohana(self.http),
            Roomi(self.http),
        ]
        searches = Searches(self.db)
        appraisals = Appraisals(self.db)
        reader = Reader(self.assistant, Gallery(self.http, data / "photos"))
        hunter = Hunter(self.db, self.events, listings, appraisals, self.duplicates, portals, geo, travel, reader)
        self.jobs = Jobs(self.db, self.events)
        self.hunts = HuntJobs(self.jobs, hunter, searches, listings)
        self.alerts = Alerts(self.db, self.events)
        self.watches = Watcher(self.db, self.jobs, self.alerts, listings.title, searches)
        overview = SearchOverview(self.jobs, self.watches, appraisals)
        self.searches = SearchEditor(
            searches, self.places, Interview(self.assistant), overview, self.alerts, self.watches
        )
        self.results = Results(searches, appraisals, listings, self.duplicates, portals)

    async def start(self) -> None:
        self.db.start()
        self.duplicates.catch_up()  # listings stored before they were compared
        self.jobs.start()
        self.watches.start()

    async def stop(self) -> None:
        self.watches.stop()
        await self.jobs.stop()
        await self.assistant.close()
        await self.http.close()
        await self.db.close()
