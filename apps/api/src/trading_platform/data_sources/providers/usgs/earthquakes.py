"""Read the USGS earthquake feed, one event's detail, and a ShakeMap ``grid.xml``.

Read live on 2026-12-23. Everything is untrusted input: an event's detail address is built from its
checked ID, never taken from the feed, and the grid file may not declare a DTD or entities.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from xml.etree import ElementTree

from trading_platform.core.geometry import MAX_NODES, Box, IntensityGrid, grid_from_values

PARSER_VERSION = "usgs-shakemap-1"
_EVENT_ID = re.compile(r"[a-z]{2}[a-z0-9]{3,30}")
_NS = "{http://earthquake.usgs.gov/eqcenter/shakemap}"


class UsgsFormatError(ValueError):
    """The answer is not what this reader knows. Nothing of it is used."""


@dataclass(frozen=True)
class Quake:
    event_id: str
    place: str
    magnitude: float
    happened_at: datetime
    updated_at: datetime
    latitude: float
    longitude: float
    depth_km: float | None
    status: str
    has_shakemap: bool


@dataclass(frozen=True)
class ShakeMapProduct:
    """One ShakeMap as USGS lists it. Several networks can publish one for the same event."""

    product_id: str  # source and code, e.g. "ci/ci38457511"
    version: str | None
    updated_at: datetime
    weight: int
    status: str
    review_status: str | None
    max_intensity: float | None  # the highest shaking anywhere on the map, as USGS states it
    grid_url: str | None
    grid_length: int | None
    grid_sha256: str | None  # hexadecimal


def valid_event_id(text: str) -> bool:
    return _EVENT_ID.fullmatch(text) is not None


def feed_url(base: str) -> str:
    return f"{base}/earthquakes/feed/v1.0/summary/4.5_month.geojson"


def event_url(base: str, event_id: str) -> str:
    if not valid_event_id(event_id):
        raise UsgsFormatError("that is not a USGS event ID")
    return f"{base}/fdsnws/event/1/query?format=geojson&eventid={event_id}"


def _load(content: bytes) -> dict[str, Any]:
    try:
        data = json.loads(content)
    except (ValueError, UnicodeDecodeError) as exc:
        raise UsgsFormatError("the USGS answer is not readable JSON") from exc
    if not isinstance(data, dict):
        raise UsgsFormatError("the USGS answer has an unknown form")
    return data


def _instant(value: Any) -> datetime:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise UsgsFormatError("a USGS time is missing")
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _quake(feature: Any) -> Quake | None:
    """None for what is not an earthquake with a size and a place."""

    try:
        properties = feature["properties"]
        event_id = str(feature["id"])
        longitude, latitude, depth = [*feature["geometry"]["coordinates"], None][:3]
        if properties.get("type") != "earthquake" or properties.get("mag") is None:
            return None
        if not valid_event_id(event_id):
            return None
        return Quake(
            event_id=event_id,
            place=" ".join(str(properties.get("place") or "Place not named").split())[:300],
            magnitude=float(properties["mag"]),
            happened_at=_instant(properties["time"]),
            updated_at=_instant(properties["updated"]),
            latitude=float(latitude),
            longitude=float(longitude),
            depth_km=None if depth is None else float(depth),
            status=str(properties.get("status") or "unknown")[:40],
            has_shakemap=",shakemap," in str(properties.get("types") or ""),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise UsgsFormatError("a USGS event has an unknown form") from exc


def parse_feed(content: bytes) -> list[Quake]:
    features = _load(content).get("features")
    if not isinstance(features, list):
        raise UsgsFormatError("the USGS feed has no list of events")
    return [quake for quake in map(_quake, features) if quake is not None]


def _hex_hash(value: Any) -> str | None:
    try:
        raw = base64.b64decode(str(value), validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw.hex() if len(raw) == 32 else None


def parse_event(content: bytes) -> tuple[Quake, list[ShakeMapProduct]]:
    feature = _load(content)
    quake = _quake(feature)
    if quake is None:
        raise UsgsFormatError("that event is not an earthquake")
    products = (feature["properties"].get("products") or {}).get("shakemap") or []
    out: list[ShakeMapProduct] = []
    for product in products:
        try:
            properties = product.get("properties") or {}
            grid = (product.get("contents") or {}).get("download/grid.xml") or {}
            length = grid.get("length")
            out.append(
                ShakeMapProduct(
                    product_id=f"{product['source']}/{product['code']}"[:120],
                    version=str(properties["version"])[:40] if "version" in properties else None,
                    updated_at=_instant(product["updateTime"]),
                    weight=int(product.get("preferredWeight") or 0),
                    status=str(product.get("status") or "UPDATE")[:20],
                    review_status=str(properties["review-status"])[:40]
                    if "review-status" in properties
                    else None,
                    max_intensity=float(properties["maxmmi"]) if "maxmmi" in properties else None,
                    grid_url=grid.get("url"),
                    grid_length=int(length) if length is not None else None,
                    grid_sha256=_hex_hash(grid.get("sha256")) if grid.get("sha256") else None,
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise UsgsFormatError("a ShakeMap entry has an unknown form") from exc
    return quake, out


def parse_grid(content: bytes) -> IntensityGrid:
    """The shaking intensity (MMI) column of a ``grid.xml``.

    The header is read as XML and the number table line by line, so a 70 MB file does not become
    millions of Python objects.
    """

    start = content.find(b"<grid_data>")
    end = content.rfind(b"</grid_data>")
    if start < 0 or end < start or start > 64_000:
        raise UsgsFormatError("the ShakeMap file has no grid")
    header = content[:start]
    if b"<!" in header:  # a DTD, an entity or a comment: none belongs here
        raise UsgsFormatError("the ShakeMap header has an unexpected declaration")
    try:
        root = ElementTree.fromstring(  # noqa: S314 - no DTD or entity can be in it (checked above)
            header + b"</shakemap_grid>"
        )
        spec = root.find(f"{_NS}grid_specification")
        if spec is None:
            raise UsgsFormatError("the ShakeMap file does not describe its grid")
        box = Box(*(float(spec.attrib[k]) for k in ("lat_min", "lat_max", "lon_min", "lon_max")))
        rows, columns = int(spec.attrib["nlat"]), int(spec.attrib["nlon"])
        fields = {f.attrib["name"]: int(f.attrib["index"]) for f in root.iter(f"{_NS}grid_field")}
        lon_at, lat_at, mmi_at = (fields[name] - 1 for name in ("LON", "LAT", "MMI"))
    except (ElementTree.ParseError, KeyError, ValueError) as exc:
        raise UsgsFormatError("the ShakeMap header has an unknown form") from exc
    if not (1 < rows and 1 < columns and rows * columns <= MAX_NODES):
        raise UsgsFormatError("the ShakeMap grid has an unusable size")
    if not (box.lat_min < box.lat_max and box.lon_min < box.lon_max):
        raise UsgsFormatError("the ShakeMap grid has unusable edges")

    table = content[start + len(b"<grid_data>") : end].strip().split(b"\n")
    values: list[float | None] = []
    try:
        first, last = table[0].split(), table[-1].split()
        for line in table:
            value = float(line.split(None, mmi_at + 1)[mmi_at])
            values.append(value if value == value else None)  # NaN is "no value here"
        # the lookup relies on this order, so it is checked and not assumed
        lat_step = (box.lat_max - box.lat_min) / (rows - 1)
        lon_step = (box.lon_max - box.lon_min) / (columns - 1)
        in_order = (
            abs(float(first[lat_at]) - box.lat_max) < lat_step
            and abs(float(first[lon_at]) - box.lon_min) < lon_step
            and abs(float(last[lat_at]) - box.lat_min) < lat_step
            and abs(float(last[lon_at]) - box.lon_max) < lon_step
        )
        if not in_order:
            raise UsgsFormatError("the ShakeMap grid is in an unknown order")
        return grid_from_values(box, rows, columns, values)
    except (IndexError, ValueError) as exc:
        if isinstance(exc, UsgsFormatError):
            raise
        raise UsgsFormatError(f"the ShakeMap grid is damaged: {exc}") from exc
