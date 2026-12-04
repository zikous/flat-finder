import io
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock
from zipfile import ZipFile

import httpx

from core.countries import countries
from core.countries.us.dahlia import Dahlia, _open_rental
from core.countries.us.geo import UsGeo, ZipIndex
from core.finder import Finder
from core.market.portal import ScanFilters
from core.places.geo import Point
from core.wishlist.search import Incompatible
from infra.http import Broken


class UnitedStatesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.row = {
            "listingID": "fixture",
            "Name": "Test Apartments",
            "Tenure": "Re-rental",
            "Status": "Active",
            "Units_Available": 2,
            "Listing_Type": "First Come, First Served",
            "Building_Zip_Code": "94110",
            "unitSummaries": {
                "general": [
                    {"unitType": "Studio", "availability": 1, "minMonthlyRent": 800, "maxMonthlyRent": 950},
                    {"unitType": "1 BR", "availability": 0, "minMonthlyRent": 1250},
                ]
            },
        }

    def test_selection(self):
        self.assertEqual(countries()["us"].money(1750), "$1,750")
        self.assertEqual(countries()["gb"].money(1750), "£1,750")

    def test_open_applications(self):
        now = datetime(2026, 12, 4, tzinfo=timezone.utc)
        self.assertTrue(_open_rental(self.row, now))
        for change in (
            {"Tenure": "Resale"},
            {"Units_Available": 0},
            {"Listing_Type": "Waitlist Listing"},
            {"Application_Due_Date": "2026-12-03T15:00:00-08:00"},
            {"Status": "Lease Up"},
        ):
            with self.subTest(change=change):
                self.assertFalse(_open_rental(self.row | change, now))

    async def test_scan(self):
        http = AsyncMock()
        http.get.return_value = httpx.Response(
            200, json={"listings": [self.row, self.row | {"Building_Zip_Code": "94103"}]}
        )
        page = await anext(Dahlia(http).scan(ScanFilters(), "94110"))
        self.assertTrue(page.last)
        self.assertEqual(len(page.listings), 1)
        home = page.listings[0]
        self.assertEqual((home.rent_pcm, home.bedrooms), (800, 0))
        self.assertIn("from $800", home.title)
        self.assertIn("eligibility", home.description)
        self.assertEqual(home.place.postcode, "94110")
        http.get.return_value = httpx.Response(200, json={})
        with self.assertRaises(Broken):
            await anext(Dahlia(http).scan(ScanFilters(), "94110"))

    async def test_foreign_jobs_and_watches_survive_country_switch(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            gb = Finder(data, countries()["gb"])
            search = gb.searches.create("UK rental", country="gb")
            queued = gb.jobs.enqueue("hunt", {"search_id": search.id})
            gb.db.execute("INSERT INTO watches(search_id, interval_minutes) VALUES(?,60)", (search.id,))
            gb.db.commit()
            await gb.http.close()
            await gb.db.close()
            us = Finder(data, countries()["us"])
            await us.start()
            try:
                self.assertEqual(us.jobs._next_jobs(), [])
                self.assertEqual(us.jobs.get(queued.id).status, "queued")
                self.assertIsNone(us.watcher.get(search.id)["next_run"])
                with self.assertRaises(Incompatible):
                    us.watch(search.id)
            finally:
                await us.stop()

    async def test_zip_lookup(self):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("US.txt", "US\t02108\tBoston\tMassachusetts\tMA\tSuffolk\t025\t\t\t42.3576\t-71.0684\t1\n")
        geo = UsGeo(None, None)
        geo.index = ZipIndex(data.getvalue())
        spot = (await geo.locate("02108-1234")).point
        self.assertEqual(await geo.search_areas_near(spot, 1), ["02108"])
        self.assertEqual(await geo.search_areas_near(Point(lat=48, lon=2), 1), [])
        self.assertIsNone(await geo.locate("00000"))
        self.assertEqual((await geo.addresses([spot]))[0].district, "Suffolk")
