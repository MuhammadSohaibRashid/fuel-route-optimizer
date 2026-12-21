# Fuel Route Optimizer API

A Django 6.1 REST API that takes a **start** and **finish** location in the USA and returns:

- the driving route (GeoJSON) and an **interactive map** of it,
- the **cost-optimal fuel stops** along the way, for a vehicle with a **500-mile range**,
- the **total fuel cost** at **10 miles per gallon**.

Fuel prices come from the supplied `fuel-prices-for-be-assessment.csv`. Routing uses the free, keyless
[OSRM](https://project-osrm.org/) public API, with **exactly one routing call per new route** and zero
calls for repeated routes.

---

## Quick start

Requires Python 3.12+ (Django 6.1 needs it).

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py import_fuel_prices                     # loads + geocodes 6,626 US stations (offline, ~2 s)
python manage.py runserver
```

Try it:

```bash
curl "http://127.0.0.1:8000/api/v1/route/?start=New York, NY&finish=Los Angeles, CA"
```

Then open the `map_url` from the response in a browser.

Run the tests (18 tests, no network needed, OSRM is mocked):

```bash
python manage.py test routing
```

---

## Endpoints

| Method | URL | Purpose |
|---|---|---|
| `GET` / `POST` | `/api/v1/route/` | Plan route, fuel stops and total cost (JSON) |
| `GET` | `/api/v1/route/map/` | Same plan drawn on a Leaflet + OpenStreetMap page (HTML) |
| `GET` | `/api/v1/health/` | Health check + number of stations loaded |

### Parameters (query string for GET, JSON body for POST)

| Name | Required | Default | Description |
|---|---|---|---|
| `start` | yes | | `"City, ST"`, `"City, State"`, `"City ST"` or `"lat,lon"` |
| `finish` | yes | | same formats |
| `start_fuel_percent` | no | `0` | Tank level at departure. `0` means every mile of the trip is paid for. `100` = leave with a full tank. |
| `stop_penalty_usd` | no | `10` | A stop must save at least this many dollars to be planned. `0` = absolute cheapest plan, even if it means many tiny top-ups. |
| `max_detour_miles` | no | `10` | How far off the route a station may be and still count. |
| `include_geometry` | no | `true` | Include the route line (GeoJSON) in the JSON. |

```http
POST /api/v1/route/
Content-Type: application/json

{"start": "Chicago, IL", "finish": "Denver, CO"}
```

### Response (abridged)

```json
{
  "start":  {"query": "New York, NY", "label": "New York, NY", "latitude": 40.748, "longitude": -73.997, "resolved_by": "local_gazetteer"},
  "finish": {"query": "Los Angeles, CA", "label": "Los Angeles, CA", "latitude": 33.973, "longitude": -118.248, "resolved_by": "local_gazetteer"},
  "vehicle": {"max_range_miles": 500.0, "miles_per_gallon": 10.0, "tank_gallons": 50.0, "start_fuel_percent": 0},
  "route": {"distance_miles": 2786.5, "duration_hours": 44.94, "stations_considered": 337,
            "max_detour_miles": 10.0, "stop_penalty_usd": 10.0,
            "geometry": {"type": "LineString", "coordinates": [[-73.99671, 40.74838], "..."]}},
  "fuel_stops": [
    {"stop_number": 1, "opis_id": 62790, "name": "7-ELEVEN #40084", "address": "US-46/US-1/US-9",
     "city": "Palisades Park", "state": "NJ", "latitude": 40.846, "longitude": -73.995,
     "price_per_gallon": 3.099, "route_mile": 0.0, "off_route_miles": 6.8,
     "fuel_on_arrival_gallons": 0.0, "gallons_purchased": 50.0, "cost_usd": 154.95},
    "..."
  ],
  "summary": {"total_fuel_cost_usd": 859.16, "total_gallons_purchased": 278.7, "trip_fuel_gallons": 278.65,
              "number_of_stops": 7, "average_price_paid": 3.0828, "route_average_price": 3.519,
              "savings_vs_route_average_usd": 121.59},
  "meta": {"external_api_calls": {"routing": 1, "geocoding": 0}, "route_from_cache": false, "compute_ms": 38.6},
  "map_url": "http://127.0.0.1:8000/api/v1/route/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA&start_fuel_percent=0"
}
```

`meta.external_api_calls` shows exactly how many outside calls each request made.

Errors: `400` bad input / location not in the USA, `422` no feasible fuel plan (e.g. a stretch with no station
for 500 miles), `502` routing service down.

---

## How it works

```
start/finish text ──► offline geocoder (29.8k US cities) ──► 1 × OSRM route call (cached)
                                                                   │
           6,626 stations in memory (KD-tree) ◄── route densified to 0.5-mile points
                                                                   │
                     stations within 10 mi of the road + their mile marker
                                                                   │
                         DP optimizer: cheapest fuel plan + stop penalty
                                                                   │
                                  JSON  +  Leaflet map page
```

1. **Geocoding without API calls.** The fuel file has no coordinates, so `import_fuel_prices` geocodes each
   truck stop once, offline, from a bundled table of 29.8k US cities
   ([kelvins/US-Cities-Database](https://github.com/kelvins/US-Cities-Database)). 7,516 of 7,531 US rows match
   directly; the remaining spellings are covered by a small alias table, so **100% are geocoded**. Canadian rows
   are skipped (the API is USA-only). Where an OPIS ID appears more than once, the lowest price is kept.
   API inputs like `"Dallas, TX"` or `"32.77,-96.79"` resolve from the same table, so **no geocoding API call** is
   made. Only unusual inputs (e.g. a street address) fall back to the free Nominatim geocoder, and its answers
   are cached.
2. **One routing call.** A single OSRM request returns the full road geometry, distance and duration. The result
   is stored in Django's file cache, so repeat requests, and the map page, cost **0** calls.
3. **Stations on the route.** The route is densified to 0.5-mile points and put in a KD-tree (3-D unit vectors,
   so distances are exact on the sphere). Every station within `max_detour_miles` gets a mile marker along the
   route. This takes a few milliseconds even coast to coast.
4. **Optimal fuel plan.** `routing/services/optimizer.py` holds two solvers:
   - `plan_fuel_stops` (used by the API): a dynamic programme over *(station, fuel level in miles)*, vectorised
     with NumPy. It minimises **fuel cost + stop_penalty × stops**. With penalty 0 it returns the true minimum
     cost. The default $10 penalty stops the plan from doing "buy 1 gallon here to save 4 cents" stops. On the
     NY→LA test route it gives 7 stops for $859.16 instead of 19 stops for $851.03.
   - `greedy_min_cost_plan`: the textbook greedy algorithm for this problem (buy just enough to reach the next
     cheaper station, otherwise fill up). It is provably optimal for pure cost and kept as an independent check.
   Both are tested against an exhaustive brute-force search on 400 random routes.
5. **Speed.** The station index and city table load once per process (pre-warmed in the background at
   startup). After the routing call, planning takes about 40 ms; a cached route returns in about 25 ms end to end.

## Assumptions

- Vehicle: 500-mile range (50-gallon tank), 10 mpg.
- **Default: the tank starts empty**, so `total_fuel_cost_usd` covers fuel for the whole trip
  (`total_gallons_purchased` ≈ `distance / 10`). The few miles to the first station are billed at that station's
  price. Use `start_fuel_percent=100` to leave with a full tank.
- The plan buys only what the trip needs, so the vehicle arrives close to empty.
- Station coordinates are town centroids (the CSV has no coordinates), so a station counts as "on route" if its
  town is within `max_detour_miles` of the road. Detour distance is reported but not added to the trip.

## Project layout

```
config/                         settings (FUEL_ROUTE block holds all tunables), urls
routing/
  models.py                     FuelStation
  serializers.py                request validation
  views.py                      RoutePlanView, RouteMapView, HealthView
  management/commands/
    import_fuel_prices.py       CSV → DB, offline geocoding
  services/
    gazetteer.py                offline US city lookup + input parsing
    geocoding.py                input → coordinates (gazetteer → cache → Nominatim), USA check
    routing_client.py           the single OSRM call + cache
    station_index.py            in-memory KD-tree of stations
    optimizer.py                DP optimizer + greedy reference
    planner.py                  orchestration + response shape
    geo.py                      vectorised geometry helpers
  templates/routing/map.html    Leaflet map
  data/                         fuel-prices CSV, US cities CSV
  tests/                        optimizer (vs brute force) + API tests
postman_collection.json
```

## Configuration

Environment variables: `OSRM_BASE_URL` (point to a self-hosted OSRM for production), `NOMINATIM_ENABLED`,
`DJANGO_DEBUG`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`. Other tunables are in `settings.FUEL_ROUTE`.

The public OSRM demo server is fine for a demo but is rate-limited. In production I would self-host OSRM (or use a
paid router) and swap the file cache for Redis.
