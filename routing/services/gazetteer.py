"""Offline US city lookup (≈29.8k cities) built from routing/data/us_cities.csv.

Used for two things, both with zero external API calls:
  1. geocoding the truck stops in the fuel-price file (by city + state), and
  2. geocoding "City, ST" inputs to the API and checking that a lat/lon is in the USA.

Source dataset: https://github.com/kelvins/US-Cities-Database
"""

from __future__ import annotations

import csv
import re
import threading
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from django.conf import settings
from scipy.spatial import cKDTree

from .geo import chord_to_miles, to_unit_xyz

STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI",
    "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
US_STATE_CODES = frozenset(STATE_NAMES.values())

# Fuel-file spellings that differ from the gazetteer (or towns it lacks).
CITY_ALIASES = {
    ("brookpark", "OH"): ("brook park", "OH"),
    ("elizabethport", "NJ"): ("elizabeth", "NJ"),
}
MANUAL_COORDS = {  # approximate town-centre coordinates
    ("evergreen", "AL"): (31.4335, -86.9569),
    ("university park", "IL"): (41.4436, -87.6836),
    ("henrico", "VA"): (37.5460, -77.4400),
    ("port wentworth", "GA"): (32.1491, -81.1632),
}

_LATLON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def normalize_city(name: str) -> str:
    name = re.sub(r"\s+", " ", name.strip().lower())
    name = re.sub(r"^(st\.?|ste\.?)\s", "saint ", name)
    return name.replace(".", "")


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    label: str
    source: str


class Gazetteer:
    def __init__(self, path):
        lookup: dict[tuple[str, str], list[tuple[float, float]]] = {}
        labels: dict[tuple[str, str], str] = {}
        lats, lons, names = [], [], []
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                state = row["STATE_CODE"]
                if state not in US_STATE_CODES:
                    continue
                lat, lon = float(row["LATITUDE"]), float(row["LONGITUDE"])
                key = (normalize_city(row["CITY"]), state)
                lookup.setdefault(key, []).append((lat, lon))
                labels.setdefault(key, f'{row["CITY"]}, {state}')
                lats.append(lat)
                lons.append(lon)
                names.append(f'{row["CITY"]}, {state}')
        # Same city name can appear more than once in a state; use the mean.
        self._lookup = {k: tuple(np.mean(v, axis=0)) for k, v in lookup.items()}
        self._labels = labels
        self._names = names
        self._tree = cKDTree(to_unit_xyz(lats, lons))

    # -- city/state lookup -------------------------------------------------
    def find(self, city: str, state: str) -> tuple[float, float, str] | None:
        """Return (lat, lon, source) for a city/state pair, or None."""
        key = (normalize_city(city), state.strip().upper())
        key = CITY_ALIASES.get(key, key)
        if key in self._lookup:
            lat, lon = self._lookup[key]
            return float(lat), float(lon), "city_centroid"
        if key in MANUAL_COORDS:
            lat, lon = MANUAL_COORDS[key]
            return lat, lon, "manual"
        return None

    def nearest_city(self, lat: float, lon: float) -> tuple[str, float]:
        chord, idx = self._tree.query(to_unit_xyz([lat], [lon])[0])
        return self._names[idx], float(chord_to_miles(chord))

    # -- free-text input parsing ------------------------------------------
    def parse(self, text: str) -> Place | None:
        """Parse "lat,lon", "City, ST", "City, State" or "City ST". No network."""
        match = _LATLON_RE.match(text)
        if match:
            lat, lon = float(match.group(1)), float(match.group(2))
            name, _ = self.nearest_city(lat, lon)
            return Place(lat, lon, f"{lat:.5f},{lon:.5f} (near {name})", "coordinates")

        cleaned = re.sub(r",?\s*(usa|us|united states)$", "", text.strip(), flags=re.IGNORECASE)
        city, state = None, None
        if "," in cleaned:
            city, state = [p.strip() for p in cleaned.rsplit(",", 1)]
        else:
            parts = cleaned.split()
            if len(parts) >= 2 and parts[-1].upper() in US_STATE_CODES:
                city, state = " ".join(parts[:-1]), parts[-1]
        if not city or not state:
            return None
        state_code = state.upper() if state.upper() in US_STATE_CODES else STATE_NAMES.get(state.lower())
        if not state_code:
            return None
        found = self.find(city, state_code)
        if not found:
            return None
        lat, lon, _ = found
        key = CITY_ALIASES.get((normalize_city(city), state_code), (normalize_city(city), state_code))
        return Place(lat, lon, self._labels.get(key, f"{city.title()}, {state_code}"), "local_gazetteer")


_lock = threading.Lock()


@lru_cache(maxsize=1)
def _build() -> Gazetteer:
    return Gazetteer(settings.FUEL_ROUTE["DATA_DIR"] / "us_cities.csv")


def get_gazetteer() -> Gazetteer:
    with _lock:
        return _build()
