"""In-memory index of all fuel stations, loaded from the DB once per process."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from ..models import FuelStation
from .geo import chord_to_miles, miles_to_chord, to_unit_xyz


@dataclass
class StationIndex:
    ids: np.ndarray
    lat: np.ndarray
    lon: np.ndarray
    price: np.ndarray
    xyz: np.ndarray
    info: list[dict]

    def __len__(self) -> int:
        return len(self.ids)

    def stations_near_route(self, route_points: np.ndarray, route_miles: np.ndarray,
                            max_detour_miles: float):
        """Find stations within ``max_detour_miles`` of the (densified) route.

        Returns arrays: station row index, mile marker along route, off-route miles.
        """
        if len(self) == 0:
            empty = np.array([], dtype=int)
            return empty, np.array([]), np.array([])
        # cheap bounding-box prefilter before the KD-tree query
        pad = max_detour_miles / 50.0 + 0.2  # degrees, generous
        lat_min, lon_min = route_points.min(axis=0) - pad
        lat_max, lon_max = route_points.max(axis=0) + pad
        mask = (self.lat >= lat_min) & (self.lat <= lat_max) & (self.lon >= lon_min) & (self.lon <= lon_max)
        rows = np.nonzero(mask)[0]
        if rows.size == 0:
            return rows, np.array([]), np.array([])

        tree = cKDTree(to_unit_xyz(route_points[:, 0], route_points[:, 1]))
        chord, nearest = tree.query(self.xyz[rows], distance_upper_bound=miles_to_chord(max_detour_miles))
        hit = np.isfinite(chord)
        rows, nearest, chord = rows[hit], nearest[hit], chord[hit]
        return rows, route_miles[nearest], chord_to_miles(chord)


_index: StationIndex | None = None
_lock = threading.Lock()


def load_index() -> StationIndex:
    rows = list(
        FuelStation.objects.values(
            "opis_id", "name", "address", "city", "state", "retail_price", "latitude", "longitude"
        )
    )
    lat = np.array([r["latitude"] for r in rows], dtype=float)
    lon = np.array([r["longitude"] for r in rows], dtype=float)
    return StationIndex(
        ids=np.array([r["opis_id"] for r in rows], dtype=int),
        lat=lat,
        lon=lon,
        price=np.array([float(r["retail_price"]) for r in rows], dtype=float),
        xyz=to_unit_xyz(lat, lon) if rows else np.empty((0, 3)),
        info=rows,
    )


def get_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                _index = load_index()
    return _index


def reset_index() -> None:
    global _index
    with _lock:
        _index = None
