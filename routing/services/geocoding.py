"""Turn the user's start/finish text into coordinates inside the USA.

Order of resolution (cheapest first):
  1. "lat,lon" or "City, ST" via the bundled gazetteer  -> 0 API calls
  2. Django cache of earlier Nominatim lookups           -> 0 API calls
  3. Nominatim (free OSM geocoder), US-only             -> 1 API call
"""

from __future__ import annotations

import hashlib
import re

import requests
from django.conf import settings
from django.core.cache import cache

from .gazetteer import Place, get_gazetteer

# A point more than this far from every US city/town is treated as outside the USA
# (catches Canada/Mexico/ocean inputs without another API call).
MAX_MILES_FROM_US_TOWN = 30.0

# Canadian provinces/territories and common non-US country names: rejected
# locally so they never cost a geocoding call.
NON_US_REGIONS = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT",
    "CANADA", "MEXICO", "MX",
}
_TRAILING_REGION = re.compile(r"[,\s]+([A-Za-z]+)\.?\s*$")


class GeocodingError(Exception):
    pass


class ExternalCallCounter:
    """Counts outbound API calls made while serving one request."""

    def __init__(self):
        self.geocoding = 0
        self.routing = 0

    @property
    def total(self) -> int:
        return self.geocoding + self.routing


def _check_in_usa(place: Place) -> Place:
    _, miles = get_gazetteer().nearest_city(place.lat, place.lon)
    if miles > MAX_MILES_FROM_US_TOWN:
        raise GeocodingError(f"'{place.label}' does not appear to be inside the USA.")
    return place


def _nominatim(text: str, counter: ExternalCallCounter) -> Place:
    cfg = settings.FUEL_ROUTE
    key = "geocode:" + hashlib.sha1(text.strip().lower().encode()).hexdigest()
    cached = cache.get(key)
    if cached:
        return Place(**cached)
    if not cfg["NOMINATIM_ENABLED"]:
        raise GeocodingError(
            f"Could not find '{text}'. Use 'City, ST' (e.g. 'Dallas, TX') or 'lat,lon'."
        )
    try:
        counter.geocoding += 1
        resp = requests.get(
            cfg["NOMINATIM_URL"],
            params={"q": text, "format": "jsonv2", "countrycodes": "us", "limit": 1},
            headers={"User-Agent": cfg["HTTP_USER_AGENT"]},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise GeocodingError(
            f"Could not look up '{text}' (geocoding service unavailable). "
            "Use 'City, ST' (e.g. 'Dallas, TX') or 'lat,lon'."
        ) from exc
    if not results:
        raise GeocodingError(f"Could not find a US location matching '{text}'.")
    top = results[0]
    place = Place(float(top["lat"]), float(top["lon"]), top.get("display_name", text), "nominatim")
    cache.set(key, place.__dict__, timeout=60 * 60 * 24 * 30)
    return place


def geocode(text: str, counter: ExternalCallCounter) -> Place:
    text = (text or "").strip()
    if not text:
        raise GeocodingError("Location is empty.")
    region = _TRAILING_REGION.search(text)
    if region and region.group(1).upper() in NON_US_REGIONS:
        raise GeocodingError(f"'{text}' is outside the USA. Start and finish must be in the USA.")
    place = get_gazetteer().parse(text)
    if place is None:
        place = _nominatim(text, counter)
    return _check_in_usa(place)
