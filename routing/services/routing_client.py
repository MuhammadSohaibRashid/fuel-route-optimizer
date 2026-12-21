"""Single call to the free OSRM routing API, with caching.

One request returns the full road geometry plus distance and duration, which is
all the fuel planner needs. Identical start/finish pairs are served from cache.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from .geo import METERS_PER_MILE
from .geocoding import ExternalCallCounter


class RoutingError(Exception):
    pass


@dataclass
class Route:
    coords: np.ndarray  # (N, 2) [lat, lon]
    distance_miles: float
    duration_hours: float
    from_cache: bool = False


def _cache_key(start, finish) -> str:
    return f"route:{start.lat:.5f},{start.lon:.5f};{finish.lat:.5f},{finish.lon:.5f}"


def get_route(start, finish, counter: ExternalCallCounter) -> Route:
    key = _cache_key(start, finish)
    cached = cache.get(key)
    if cached:
        return Route(np.asarray(cached["coords"]), cached["distance_miles"],
                     cached["duration_hours"], from_cache=True)

    cfg = settings.FUEL_ROUTE
    url = (
        f'{cfg["OSRM_BASE_URL"].rstrip("/")}/route/v1/driving/'
        f"{start.lon:.6f},{start.lat:.6f};{finish.lon:.6f},{finish.lat:.6f}"
    )
    params = {"overview": "full", "geometries": "geojson", "alternatives": "false", "steps": "false"}
    try:
        counter.routing += 1
        resp = requests.get(url, params=params, timeout=cfg["OSRM_TIMEOUT_SECONDS"],
                            headers={"User-Agent": cfg["HTTP_USER_AGENT"]})
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise RoutingError(f"Routing service unavailable: {exc}") from exc

    if resp.status_code != 200 or data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError(f"No drivable route found ({data.get('code')}: {data.get('message', '')}).")

    best = data["routes"][0]
    lonlat = np.asarray(best["geometry"]["coordinates"], dtype=float)
    coords = lonlat[:, ::-1]  # -> [lat, lon]
    route = Route(coords, best["distance"] / METERS_PER_MILE, best["duration"] / 3600.0)
    cache.set(key, {"coords": coords.round(6).tolist(), "distance_miles": route.distance_miles,
                    "duration_hours": route.duration_hours})
    return route
