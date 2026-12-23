"""The assistant's drawing tool (M10.12, M10.18): ``get_drawing_objects``.

* **Semantic, not pixels** (M10.18): the type, the anchors (time and exact price), the Fibonacci
  ratios and the calculation mode, the timeframe visibility policy and the label, from the stored M7
  geometry. Colours, widths and line styles are presentation (M7.103) and are not returned; the
  model may describe a drawing only from what is here.
* **The user's own drawings.** Drawings belong to the signed-in user; the owner is taken from the
  turn's principal, never from the model, so another user's drawings cannot be named.
* **Point in time is the tool's job** (M10.27). The store keeps a drawing's current state only. In
  point-in-time mode a drawing created after the decision time does not exist, one deleted before it
  is gone, and one changed after it (a later edit, move or delete: ``updated_at`` is bumped by every
  change, a delete included) is WITHHELD and counted, because its state then is not known.
* **Typed text is untrusted.** A drawing's text and a level's label are the user's words and may
  have been pasted from anywhere: they are cleaned, flagged and kept under ``untrusted``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant import permissions
from trading_platform.assistant.market_read import ns_to_utc
from trading_platform.assistant.tools.common import decision_time, json_size, untrusted, utc
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.assistant.tools.shared import instrument_exists
from trading_platform.drawings.models import ChartDrawing
from trading_platform.instruments.enums import InstrumentType
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.session_memory import CHART_ONLY

SessionFactory = async_sessionmaker[AsyncSession]

MAX_DRAWINGS = 50
DRAWINGS_BYTES = 48_000
MAX_TEXT = (
    2000  # the longest excerpt of a drawing's text shown to the model (not the storage limit)
)

UUID = {"type": "string", "format": "uuid"}
_OPTIONS = ("extend_left", "extend_right", "reverse", "calculation_mode")


def _anchor(raw: Mapping[str, Any]) -> dict[str, Any]:
    time_ns = raw.get("time_ns")
    return {
        "time": ns_to_utc(int(time_ns)) if time_ns is not None else None,
        "price": raw.get("price"),
    }


def _level(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ratio": raw["ratio"],
        "visible": raw["visible"],
        "untrusted": {"label": untrusted(raw.get("label"), MAX_TEXT)},
    }


def _drawing(row: ChartDrawing) -> dict[str, Any]:
    options = row.geometry_options
    text = options.get("text")
    levels = options.get("levels")
    return {
        "drawing_id": str(row.drawing_id),
        "drawing_type": row.drawing_type,
        "scope": row.scope,
        "hidden": row.hidden,
        "locked": row.locked,
        "price_basis": row.price_basis,
        "anchors": [_anchor(a) for a in row.anchors],
        "options": {name: options[name] for name in _OPTIONS if name in options},
        "levels": [_level(level) for level in levels] if levels is not None else None,
        "visibility": dict(row.visibility),
        "created_at": utc(row.created_at),
        "updated_at": utc(row.updated_at),
        "untrusted": {"text": untrusted(text, MAX_TEXT)},
    }


def _drawing_objects(sessions: SessionFactory) -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        moment = context.as_of
        instrument_id = uuid.UUID(arguments["instrument_id"])
        limit = int(arguments.get("limit", MAX_DRAWINGS))
        mine = (
            ChartDrawing.owner_user_id == context.principal.user_id,
            ChartDrawing.instrument_id == instrument_id,
            ChartDrawing.deleted_at.is_(None),
        )
        # every change bumps updated_at, so a drawing last changed by `moment` existed by then
        known = mine if moment is None else (*mine, ChartDrawing.updated_at <= moment)
        async with sessions() as session:
            rows = (
                (
                    await session.execute(
                        select(ChartDrawing)
                        .where(*known)
                        .order_by(
                            ChartDrawing.z_index, ChartDrawing.created_at, ChartDrawing.drawing_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            instrument = await session.get(Instrument, instrument_id)
            # the anchors are prices read off a chart whose source may not reach a model
            chart_only = (
                instrument is not None
                and instrument.instrument_type == InstrumentType.FX_SPOT_PAIR.value
            )
            withheld = 0
            if moment is not None:
                withheld = (
                    await session.execute(
                        select(func.count()).where(
                            ChartDrawing.owner_user_id == context.principal.user_id,
                            ChartDrawing.instrument_id == instrument_id,
                            ChartDrawing.created_at <= moment,
                            ChartDrawing.updated_at > moment,
                            (ChartDrawing.deleted_at.is_(None))
                            | (ChartDrawing.deleted_at > moment),
                        )
                    )
                ).scalar_one()

        if chart_only:
            return {
                "instrument_id": arguments["instrument_id"],
                "as_of": utc(when),
                "drawings": [],
                "drawings_returned": 0,
                "drawings_omitted": len(rows),
                "withheld_changed_since": withheld,
                "note": f"Drawings on this instrument are withheld: {CHART_ONLY}.",
            }

        def result_for(count: int) -> dict[str, Any]:
            shown = rows[:count]
            return {
                "instrument_id": arguments["instrument_id"],
                "as_of": utc(when),
                "drawings": [_drawing(row) for row in shown],
                "drawings_returned": len(shown),
                "drawings_omitted": len(rows) - len(shown),
                "withheld_changed_since": withheld,
                "note": (
                    "The user's own drawings on this instrument, from stored geometry (anchors "
                    "are a time and an exact price). Describe a drawing only from what is here. "
                    + (
                        "Point-in-time view: drawings changed after that moment are withheld. "
                        if moment is not None
                        else ""
                    )
                    + "Text and labels are the user's words under untrusted."
                ),
            }

        count = limit
        body = result_for(count)
        while json_size(body) > DRAWINGS_BYTES and count > 1:
            count -= 1
            body = result_for(count)
        return body

    return ToolSpec(
        name="get_drawing_objects",
        version="1.0.0",
        description=(
            "The user's own chart drawings on one instrument (trend lines, horizontal lines, "
            "rectangles, Fibonacci retracements and so on) as stored: type, anchors (time and "
            "price), ratios, labels and when each is shown. Describe a drawing only from this."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instrument_id": {**UUID, "description": "The instrument."},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_DRAWINGS,
                    "description": f"The most drawings to return (default {MAX_DRAWINGS}).",
                },
            },
            "required": ["instrument_id"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=instrument_exists(sessions),
        timeout_ms=5000,
        max_result_bytes=DRAWINGS_BYTES,
        required_permissions=(permissions.WORKSPACE_READ,),
        honors_as_of=True,
    )


def register_drawing_tools(registry: ToolRegistry, sessions: SessionFactory) -> None:
    registry.register(_drawing_objects(sessions))
