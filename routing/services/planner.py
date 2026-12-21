"""Glue: geocode -> one routing call -> stations on route -> optimal fuel plan."""

from __future__ import annotations

import time

import numpy as np
from django.conf import settings

from .geo import densify, downsample
from .geocoding import ExternalCallCounter, geocode
from .optimizer import Candidate, plan_fuel_stops
from .routing_client import get_route
from .station_index import get_index


def build_plan(start_text: str, finish_text: str, max_detour_miles: float | None = None,
               start_fuel_percent: float = 0.0, stop_penalty_usd: float | None = None,
               include_geometry: bool = True) -> dict:
    t0 = time.perf_counter()
    cfg = settings.FUEL_ROUTE
    range_miles, mpg = cfg["VEHICLE_RANGE_MILES"], cfg["VEHICLE_MPG"]
    detour = cfg["DEFAULT_MAX_DETOUR_MILES"] if max_detour_miles is None else max_detour_miles
    penalty = cfg["DEFAULT_STOP_PENALTY_USD"] if stop_penalty_usd is None else stop_penalty_usd
    calls = ExternalCallCounter()

    start = geocode(start_text, calls)
    finish = geocode(finish_text, calls)
    route = get_route(start, finish, calls)

    # Locate every station within `detour` miles of the road and its mile marker.
    points, cum = densify(route.coords, step_miles=0.5)
    if cum[-1] > 0:
        cum = cum * (route.distance_miles / cum[-1])  # align with OSRM road distance
    index = get_index()
    rows, miles, off = index.stations_near_route(points, cum, detour)

    candidates = [Candidate(float(m), float(index.price[r]), int(r)) for r, m in zip(rows, miles)]
    off_by_row = dict(zip(rows.tolist(), off.tolist()))
    plan = plan_fuel_stops(
        candidates, route.distance_miles, range_miles, mpg,
        start_fuel_miles=range_miles * start_fuel_percent / 100.0,
        stop_penalty_usd=penalty,
    )

    stops = []
    for n, p in enumerate(plan.purchases, start=1):
        r = p.candidate.ref
        info = index.info[r]
        gallons = p.miles_of_fuel / mpg
        stops.append({
            "stop_number": n,
            "opis_id": info["opis_id"],
            "name": info["name"],
            "address": info["address"],
            "city": info["city"],
            "state": info["state"],
            "latitude": round(float(index.lat[r]), 6),
            "longitude": round(float(index.lon[r]), 6),
            "price_per_gallon": round(float(index.price[r]), 4),
            "route_mile": round(p.candidate.mile, 1),
            "off_route_miles": round(off_by_row[r], 1),
            "fuel_on_arrival_gallons": round(p.fuel_on_arrival_miles / mpg, 2),
            "gallons_purchased": round(gallons, 2),
            "cost_usd": round(gallons * p.candidate.price, 2),
        })

    corridor_avg = float(np.mean(index.price[rows])) if rows.size else None
    trip_gallons = route.distance_miles / mpg
    result = {
        "start": {"query": start_text, "label": start.label, "latitude": start.lat,
                  "longitude": start.lon, "resolved_by": start.source},
        "finish": {"query": finish_text, "label": finish.label, "latitude": finish.lat,
                   "longitude": finish.lon, "resolved_by": finish.source},
        "vehicle": {"max_range_miles": range_miles, "miles_per_gallon": mpg,
                    "tank_gallons": range_miles / mpg, "start_fuel_percent": start_fuel_percent},
        "route": {
            "distance_miles": round(float(route.distance_miles), 1),
            "duration_hours": round(float(route.duration_hours), 2),
            "stations_considered": int(rows.size),
            "max_detour_miles": detour,
            "stop_penalty_usd": penalty,
        },
        "fuel_stops": stops,
        "summary": {
            "total_fuel_cost_usd": round(float(plan.total_cost), 2),
            "total_gallons_purchased": round(float(plan.total_gallons), 2),
            "trip_fuel_gallons": round(float(trip_gallons), 2),
            "number_of_stops": len(stops),
            "average_price_paid": round(float(plan.total_cost / plan.total_gallons), 4) if plan.total_gallons else None,
            "route_average_price": round(corridor_avg, 4) if corridor_avg else None,
            "savings_vs_route_average_usd": (
                round(corridor_avg * plan.total_gallons - float(plan.total_cost), 2) if corridor_avg else None
            ),
        },
        "meta": {
            "external_api_calls": {"routing": calls.routing, "geocoding": calls.geocoding},
            "route_from_cache": route.from_cache,
            "compute_ms": None,
        },
    }
    if include_geometry:
        thin = downsample(route.coords, cfg["MAX_GEOMETRY_POINTS"])
        result["route"]["geometry"] = {
            "type": "LineString",
            "coordinates": [[round(lon, 5), round(lat, 5)] for lat, lon in thin.tolist()],
        }
    result["meta"]["compute_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return result
