"""Read active alerts from ``api.weather.gov``.

Read live on 2026-12-23. Most alerts name forecast zones and carry no polygon of their own (465 of
522 that day). Those are counted and not drawn: a zone is much larger than what is at risk in it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from trading_platform.core.geometry import Area, checked_ring

PARSER_VERSION = "nws-alert-1"


class NwsFormatError(ValueError):
    """The answer is not what this reader knows. Nothing of it is used."""


@dataclass(frozen=True)
class Alert:
    alert_id: str
    event: str
    headline: str
    area: str
    sent_at: datetime
    starts_at: datetime
    ends_at: datetime | None
    severity: str
    certainty: str
    sender: str
    replaces: tuple[str, ...]
    areas: tuple[Area, ...]


@dataclass(frozen=True)
class AlertPage:
    alerts: list[Alert]  # those with their own polygon
    zone_only: int


def alerts_url(base: str) -> str:
    """The same fixed request every time: serious alerts for the whole country."""

    return (
        f"{base}/alerts/active?status=actual&message_type=alert,update"
        "&severity=Extreme,Severe&certainty=Observed,Likely"
    )


def _instant(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("a time has no zone")
    return parsed.astimezone(UTC)


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").replace("\x00", "").split())[:limit]


def _areas(geometry: dict[str, Any]) -> tuple[Area, ...]:
    kind, coordinates = geometry.get("type"), geometry.get("coordinates") or []
    polygons = {"Polygon": [coordinates], "MultiPolygon": coordinates}.get(str(kind))
    if polygons is None:
        raise ValueError("an alert has an unknown shape")
    return tuple(Area([checked_ring(ring) for ring in polygon]) for polygon in polygons if polygon)


def parse_alerts(content: bytes) -> AlertPage:
    try:
        features = json.loads(content)["features"]
        alerts: list[Alert] = []
        zone_only = 0
        for feature in features:
            properties = feature["properties"]
            if not feature.get("geometry"):
                zone_only += 1
                continue
            sent = _instant(properties["sent"])
            if sent is None:
                raise ValueError("an alert has no time")
            alerts.append(
                Alert(
                    alert_id=str(properties["id"])[:200],
                    event=_text(properties["event"], 120),
                    headline=_text(properties.get("headline"), 400),
                    area=_text(properties.get("areaDesc"), 400),
                    sent_at=sent,
                    starts_at=_instant(properties.get("onset"))
                    or _instant(properties.get("effective"))
                    or sent,
                    ends_at=_instant(properties.get("ends")) or _instant(properties.get("expires")),
                    severity=_text(properties.get("severity"), 20),
                    certainty=_text(properties.get("certainty"), 20),
                    sender=_text(properties.get("senderName"), 120),
                    replaces=tuple(
                        str(reference["identifier"])[:200]
                        for reference in properties.get("references") or []
                    ),
                    areas=_areas(feature["geometry"]),
                )
            )
    except (KeyError, TypeError, ValueError, AttributeError, UnicodeDecodeError) as exc:
        raise NwsFormatError("the weather alerts have an unknown form") from exc
    return AlertPage(alerts, zone_only)
