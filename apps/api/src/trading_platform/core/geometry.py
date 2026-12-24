"""Shapes on the map: a shaking grid and areas made of rings. Pure functions, no I/O."""

from __future__ import annotations

import math
import sys
import zlib
from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

Ring = list[list[float]]  # [[longitude, latitude], ...]

#: Values are kept as whole thousandths, which is finer than any ShakeMap publishes.
_SCALE = 1000
_MISSING = -1
MAX_NODES = 6_000_000


@dataclass(frozen=True)
class Box:
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float

    def contains(self, lat: float, lon: float) -> bool:
        return self.lat_min <= lat <= self.lat_max and self.lon_min <= lon <= self.lon_max


@dataclass(frozen=True)
class IntensityGrid:
    """Shaking intensity on a regular grid, rows from north to south, columns from west to east."""

    box: Box
    rows: int
    columns: int
    values: array[int] = field(repr=False)

    def at(self, lat: float, lon: float) -> float | None:
        """The value at the nearest grid point; None outside the mapped area."""

        box = self.box
        if not box.contains(lat, lon):
            return None
        row = round((box.lat_max - lat) / (box.lat_max - box.lat_min) * (self.rows - 1))
        column = round((lon - box.lon_min) / (box.lon_max - box.lon_min) * (self.columns - 1))
        value = self.values[row * self.columns + column]
        return None if value == _MISSING else value / _SCALE

    def pack(self) -> bytes:
        data = array("h", self.values)
        if sys.byteorder == "big":
            data.byteswap()
        return zlib.compress(data.tobytes(), 9)

    def spec(self) -> dict[str, Any]:
        box = self.box
        return {
            "rows": self.rows,
            "columns": self.columns,
            "lat_min": box.lat_min,
            "lat_max": box.lat_max,
            "lon_min": box.lon_min,
            "lon_max": box.lon_max,
        }

    @classmethod
    def unpack(cls, spec: dict[str, Any], data: bytes) -> IntensityGrid:
        values = array("h")
        values.frombytes(zlib.decompress(data))
        if sys.byteorder == "big":
            values.byteswap()
        rows, columns = int(spec["rows"]), int(spec["columns"])
        if len(values) != rows * columns:
            raise ValueError("the stored shaking grid is damaged")
        box = Box(spec["lat_min"], spec["lat_max"], spec["lon_min"], spec["lon_max"])
        return cls(box, rows, columns, values)

    def bands(self, lowest: int, *, most_cells: int = 160) -> dict[int, list[list[float]]]:
        """Rectangles [west, south, east, north] for drawing, grouped by whole intensity.

        The grid is thinned for the screen, keeping the highest value of each block. Only the
        drawing uses this; a facility's value always comes from ``at``.
        """

        step = max(1, math.ceil(max(self.rows, self.columns) / most_cells))
        lat_step = (self.box.lat_max - self.box.lat_min) / (self.rows - 1)
        lon_step = (self.box.lon_max - self.box.lon_min) / (self.columns - 1)
        out: dict[int, list[list[float]]] = {}
        for top in range(0, self.rows, step):
            bottom = min(top + step, self.rows)
            north = self.box.lat_max - (top - 0.5) * lat_step
            south = self.box.lat_max - (bottom - 0.5) * lat_step
            run: tuple[int, int] | None = None  # (band, first column)
            for left in range(0, self.columns + step, step):
                band = 0
                if left < self.columns:
                    right = min(left + step, self.columns)
                    peak = max(
                        max(self.values[row * self.columns + left : row * self.columns + right])
                        for row in range(top, bottom)
                    )
                    band = peak // _SCALE if peak >= lowest * _SCALE else 0
                if run is not None and run[0] != band:
                    west = self.box.lon_min + (run[1] - 0.5) * lon_step
                    east = self.box.lon_min + (min(left, self.columns) - 0.5) * lon_step
                    out.setdefault(run[0], []).append(
                        [round(west, 4), round(south, 4), round(east, 4), round(north, 4)]
                    )
                    run = None
                if run is None and band:
                    run = (band, left)
        return out


def grid_from_values(
    box: Box, rows: int, columns: int, values: Sequence[float | None]
) -> IntensityGrid:
    packed = array(
        "h", (_MISSING if v is None or not 0 <= v <= 12 else round(v * _SCALE) for v in values)
    )
    if len(packed) != rows * columns:
        raise ValueError(f"expected {rows * columns} grid points, found {len(packed)}")
    return IntensityGrid(box, rows, columns, packed)


@dataclass(frozen=True)
class Area:
    """One polygon: an outer ring, then any holes. ``value`` is a wind speed in knots, or None."""

    rings: list[Ring]
    value: float | None = None

    def contains(self, lat: float, lon: float) -> bool:
        return _in_ring(self.rings[0], lat, lon) and not any(
            _in_ring(hole, lat, lon) for hole in self.rings[1:]
        )


def _in_ring(ring: Ring, lat: float, lon: float) -> bool:
    inside = False
    x1, y1 = ring[-1]
    for x2, y2 in ring:
        if (y1 > lat) != (y2 > lat) and lon < (x1 - x2) * (lat - y2) / (y1 - y2) + x2:
            inside = not inside
        x1, y1 = x2, y2
    return inside


def box_of(areas: Sequence[Area]) -> Box:
    points = [point for area in areas for point in area.rings[0]]
    if not points:
        raise ValueError("no area to measure")
    lons = [p[0] for p in points]
    lats = [p[1] for p in points]
    return Box(min(lats), max(lats), min(lons), max(lons))


def checked_ring(points: Sequence[Sequence[Any]]) -> Ring:
    """A closed ring of real coordinates, or ValueError."""

    ring: Ring = []
    for point in points:
        lon, lat = float(point[0]), float(point[1])
        if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180):
            raise ValueError("a coordinate is outside the map")
        if not -90 <= lat <= 90:
            raise ValueError("a coordinate is outside the map")
        ring.append([lon, lat])
    if len(ring) < 4 or ring[0] != ring[-1]:
        raise ValueError("the area's outline is not closed")
    return ring
