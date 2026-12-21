"""Small, dependency-light geometry helpers (all distances in miles)."""

from __future__ import annotations

import numpy as np

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344


def to_unit_xyz(lat, lon) -> np.ndarray:
    """Convert lat/lon degrees (scalars or arrays) to 3-D unit vectors.

    Euclidean (chord) distance between unit vectors is monotonic with
    great-circle distance, so a KD-tree over these points gives exact
    nearest-neighbour results on the sphere.
    """
    lat = np.radians(np.asarray(lat, dtype=float))
    lon = np.radians(np.asarray(lon, dtype=float))
    cos_lat = np.cos(lat)
    return np.column_stack((cos_lat * np.cos(lon), cos_lat * np.sin(lon), np.sin(lat)))


def miles_to_chord(miles: float) -> float:
    """Great-circle miles -> chord length on the unit sphere."""
    return 2.0 * np.sin(miles / (2.0 * EARTH_RADIUS_MILES))


def chord_to_miles(chord):
    chord = np.clip(np.asarray(chord, dtype=float), 0.0, 2.0)
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(chord / 2.0)


def haversine_miles(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (
        np.sin((lat2 - lat1) / 2.0) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def densify(coords: np.ndarray, step_miles: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """Insert points so no gap along the polyline exceeds ``step_miles``.

    ``coords`` is an (N, 2) array of [lat, lon]. Returns (points, cumulative
    miles). Fully vectorised: a 3,000-mile route takes a few milliseconds.
    """
    lat, lon = coords[:, 0], coords[:, 1]
    seg = haversine_miles(lat[:-1], lon[:-1], lat[1:], lon[1:])
    parts = np.maximum(1, np.ceil(seg / step_miles).astype(int))
    seg_idx = np.repeat(np.arange(len(seg)), parts)
    # fraction along each segment for every inserted point
    starts = np.repeat(np.cumsum(parts) - parts, parts)
    frac = (np.arange(parts.sum()) - starts) / np.repeat(parts, parts)
    p_lat = lat[seg_idx] + (lat[seg_idx + 1] - lat[seg_idx]) * frac
    p_lon = lon[seg_idx] + (lon[seg_idx + 1] - lon[seg_idx]) * frac
    points = np.vstack((np.column_stack((p_lat, p_lon)), coords[-1:]))
    cum_at_seg_start = np.concatenate(([0.0], np.cumsum(seg)))
    cum = np.concatenate(
        (cum_at_seg_start[seg_idx] + seg[seg_idx] * frac, [cum_at_seg_start[-1]])
    )
    return points, cum


def downsample(coords: np.ndarray, max_points: int) -> np.ndarray:
    """Evenly thin a polyline for display, always keeping both endpoints."""
    if len(coords) <= max_points:
        return coords
    idx = np.unique(np.linspace(0, len(coords) - 1, max_points).round().astype(int))
    return coords[idx]
