"""Read ``CurrentStorms.json`` and the *initial wind extent* file of a storm.

Only the current wind extent is used. ``trackCone`` is never read: the cone shows where the centre
may go, not where damage is.
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from xml.etree import ElementTree

from trading_platform.core.geometry import Area, checked_ring

PARSER_VERSION = "nhc-wind-1"
_KML = "{http://www.opengis.net/kml/2.2}"
_MAX_KML_BYTES = 20 * 1024 * 1024
_WINDS = (34, 50, 64)
CLASSES = {
    "TD": "Tropical depression",
    "STD": "Subtropical depression",
    "TS": "Tropical storm",
    "HU": "Hurricane",
    "STS": "Subtropical storm",
    "PTC": "Post-tropical cyclone",
    "TY": "Typhoon",
    "PC": "Potential tropical cyclone",
}


class NhcFormatError(ValueError):
    """The answer is not what this reader knows. Nothing of it is used."""


@dataclass(frozen=True)
class Storm:
    storm_id: str
    name: str
    classification: str
    wind_knots: float | None
    latitude: float
    longitude: float
    updated_at: datetime
    advisory: str | None
    wind_url: str | None


def storms_url(base: str) -> str:
    return f"{base}/CurrentStorms.json"


def _instant(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("a time has no zone")
    return parsed.astimezone(UTC)


def parse_storms(content: bytes) -> list[Storm]:
    try:
        out = []
        for storm in json.loads(content)["activeStorms"]:
            wind = storm.get("initialWindExtent") or {}
            out.append(
                Storm(
                    storm_id=str(storm["id"]).lower()[:20],
                    name=" ".join(str(storm["name"]).split())[:80],
                    classification=str(storm["classification"])[:10],
                    wind_knots=float(storm["intensity"]) if storm.get("intensity") else None,
                    latitude=float(storm["latitudeNumeric"]),
                    longitude=float(storm["longitudeNumeric"]),
                    updated_at=_instant(wind.get("issuance") or storm["lastUpdate"]),
                    advisory=str(wind["advNum"])[:10] if wind.get("advNum") else None,
                    wind_url=str(wind["kmzFile"]) if wind.get("kmzFile") else None,
                )
            )
        return out
    except (KeyError, TypeError, ValueError, AttributeError, UnicodeDecodeError) as exc:
        raise NhcFormatError("the storm list has an unknown form") from exc


def _ring(element: ElementTree.Element | None) -> list[list[float]]:
    text = element.findtext(f"{_KML}LinearRing/{_KML}coordinates") if element is not None else None
    return checked_ring([point.split(",")[:2] for point in (text or "").split()])


def parse_wind_extent(content: bytes) -> list[Area]:
    """Areas with winds of at least 34, 50 or 64 knots now. Empty when there are none."""

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = [i for i in archive.infolist() if i.filename.lower().endswith(".kml")]
            if len(names) != 1 or names[0].file_size > _MAX_KML_BYTES:
                raise NhcFormatError("the wind file does not hold one map")
            with archive.open(names[0]) as handle:
                kml = handle.read(_MAX_KML_BYTES + 1)
        if len(kml) > _MAX_KML_BYTES or b"<!DOCTYPE" in kml or b"<!ENTITY" in kml:
            raise NhcFormatError("the wind file is not acceptable")
        root = ElementTree.fromstring(kml)  # noqa: S314 - no DTD or entity (checked above)
        areas: list[Area] = []
        for placemark in root.iter(f"{_KML}Placemark"):
            knots = int((placemark.findtext(f"{_KML}name") or "").split()[0])
            if knots not in _WINDS:
                raise NhcFormatError("the wind file names an unknown wind speed")
            for polygon in placemark.iter(f"{_KML}Polygon"):
                rings = [_ring(polygon.find(f"{_KML}outerBoundaryIs"))]
                rings += [_ring(hole) for hole in polygon.findall(f"{_KML}innerBoundaryIs")]
                areas.append(Area(rings, float(knots)))
        return areas
    except NhcFormatError:
        raise
    except (zipfile.BadZipFile, ElementTree.ParseError, IndexError, ValueError, OSError) as exc:
        raise NhcFormatError("the wind file has an unknown form") from exc
