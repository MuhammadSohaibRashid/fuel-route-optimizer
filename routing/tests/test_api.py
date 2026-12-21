"""End-to-end API tests. The OSRM call is mocked with a realistic multi-state
polyline so tests run offline and we can assert the number of external calls."""

import time
from io import StringIO
from itertools import pairwise
from unittest import mock

import numpy as np
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from routing.services.gazetteer import get_gazetteer
from routing.services.geo import METERS_PER_MILE, densify
from routing.services.station_index import reset_index

# Interstate-ish waypoints (I-80 / I-76 / I-70 / I-15 corridor) NY -> LA
CROSS_COUNTRY = [
    ("New York", "NY"), ("Newark", "NJ"), ("Allentown", "PA"), ("Harrisburg", "PA"),
    ("Breezewood", "PA"), ("Pittsburgh", "PA"), ("Columbus", "OH"), ("Dayton", "OH"),
    ("Indianapolis", "IN"), ("Terre Haute", "IN"), ("Effingham", "IL"), ("Saint Louis", "MO"),
    ("Columbia", "MO"), ("Kansas City", "MO"), ("Topeka", "KS"), ("Salina", "KS"),
    ("Hays", "KS"), ("Colby", "KS"), ("Limon", "CO"), ("Denver", "CO"), ("Grand Junction", "CO"),
    ("Green River", "UT"), ("Salina", "UT"), ("Cedar City", "UT"), ("Saint George", "UT"),
    ("Las Vegas", "NV"), ("Barstow", "CA"), ("Victorville", "CA"), ("Los Angeles", "CA"),
]


def fake_osrm_payload(waypoints):
    gaz = get_gazetteer()
    pts = np.array([gaz.find(c, s)[:2] for c, s in waypoints])
    dense, cum = densify(pts, step_miles=2.0)
    road_miles = cum[-1] * 1.08  # roads are a bit longer than straight lines
    return {
        "code": "Ok",
        "routes": [{
            "distance": road_miles * METERS_PER_MILE,
            "duration": road_miles / 62 * 3600,
            "geometry": {"type": "LineString", "coordinates": dense[:, ::-1].tolist()},
        }],
    }


def mocked_get(payload):
    response = mock.Mock(status_code=200)
    response.json.return_value = payload
    return mock.patch("routing.services.routing_client.requests.get", return_value=response)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class RouteApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("import_fuel_prices", stdout=StringIO())

    def setUp(self):
        cache.clear()
        reset_index()
        self.client = APIClient()

    def test_cross_country_plan(self):
        with mocked_get(fake_osrm_payload(CROSS_COUNTRY)) as get:
            t0 = time.perf_counter()
            resp = self.client.get("/api/v1/route/", {"start": "New York, NY", "finish": "Los Angeles, CA"})
            elapsed = time.perf_counter() - t0
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(get.call_count, 1)
        self.assertEqual(data["meta"]["external_api_calls"], {"routing": 1, "geocoding": 0})

        stops = data["fuel_stops"]
        distance = data["route"]["distance_miles"]
        self.assertGreaterEqual(len(stops), int(distance // 500))
        # never more than 500 miles between consecutive stops / to the finish
        marks = [0.0] + [s["route_mile"] for s in stops] + [distance]
        self.assertTrue(all(b - a <= 500.5 for a, b in pairwise(marks)), marks)
        # tank starts empty, so gallons bought == trip gallons (10 mpg)
        self.assertAlmostEqual(data["summary"]["total_gallons_purchased"], distance / 10, delta=0.1)
        self.assertAlmostEqual(
            data["summary"]["total_fuel_cost_usd"], sum(s["cost_usd"] for s in stops), delta=0.05
        )
        self.assertTrue(all(s["gallons_purchased"] <= 50.01 for s in stops))
        self.assertEqual(data["route"]["geometry"]["type"], "LineString")
        self.assertIn("/api/v1/route/map/?", data["map_url"])
        self.assertLess(elapsed, 2.0)

    def test_repeat_request_and_map_use_cache_not_api(self):
        with mocked_get(fake_osrm_payload(CROSS_COUNTRY)) as get:
            first = self.client.post("/api/v1/route/", {"start": "New York, NY", "finish": "Los Angeles, CA"},
                                     format="json").json()
            second = self.client.post("/api/v1/route/", {"start": "New York, NY", "finish": "Los Angeles, CA"},
                                      format="json").json()
            page = self.client.get(first["map_url"])
        self.assertEqual(get.call_count, 1)
        self.assertTrue(second["meta"]["route_from_cache"])
        self.assertEqual(second["meta"]["external_api_calls"]["routing"], 0)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "leaflet")
        self.assertContains(page, "plan-data")

    def test_start_with_full_tank_short_trip_costs_nothing(self):
        with mocked_get(fake_osrm_payload([("Dallas", "TX"), ("Waco", "TX"), ("Austin", "TX")])):
            data = self.client.get("/api/v1/route/", {"start": "Dallas, TX", "finish": "Austin, TX",
                                                      "start_fuel_percent": 100}).json()
        self.assertEqual(data["fuel_stops"], [])
        self.assertEqual(data["summary"]["total_fuel_cost_usd"], 0)

    def test_validation_errors(self):
        self.assertEqual(self.client.get("/api/v1/route/", {"start": "Dallas, TX"}).status_code, 400)
        resp = self.client.get("/api/v1/route/", {"start": "45.50,-73.57", "finish": "Dallas, TX"})
        self.assertEqual(resp.status_code, 400)  # Montreal: outside USA
        self.assertIn("USA", resp.json()["error"])

    @override_settings(FUEL_ROUTE={**__import__("django.conf").conf.settings.FUEL_ROUTE, "NOMINATIM_ENABLED": False})
    def test_unknown_place_without_geocoder(self):
        resp = self.client.get("/api/v1/route/", {"start": "Qwertyville, TX", "finish": "Dallas, TX"})
        self.assertEqual(resp.status_code, 400)

    def test_routing_failure_returns_502(self):
        with mock.patch("routing.services.routing_client.requests.get",
                        side_effect=__import__("requests").ConnectionError("down")):
            resp = self.client.get("/api/v1/route/", {"start": "Dallas, TX", "finish": "Austin, TX"})
        self.assertEqual(resp.status_code, 502)

    def test_health(self):
        self.assertEqual(self.client.get("/api/v1/health/").json()["stations_loaded"], 6626)

    def test_stop_penalty_param_changes_plan(self):
        with mocked_get(fake_osrm_payload(CROSS_COUNTRY)):
            cheapest = self.client.get("/api/v1/route/", {"start": "New York, NY", "finish": "Los Angeles, CA",
                                                          "stop_penalty_usd": 0}).json()
            practical = self.client.get("/api/v1/route/", {"start": "New York, NY",
                                                           "finish": "Los Angeles, CA"}).json()
        self.assertLessEqual(cheapest["summary"]["total_fuel_cost_usd"],
                             practical["summary"]["total_fuel_cost_usd"])
        self.assertLess(practical["summary"]["number_of_stops"], cheapest["summary"]["number_of_stops"])
        self.assertIn("stop_penalty_usd=0", cheapest["map_url"])

    def test_canadian_input_rejected_without_api_call(self):
        with mock.patch("routing.services.geocoding.requests.get") as geo:
            resp = self.client.get("/api/v1/route/", {"start": "Toronto, ON", "finish": "Dallas, TX"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("outside the USA", resp.json()["error"])
        geo.assert_not_called()
