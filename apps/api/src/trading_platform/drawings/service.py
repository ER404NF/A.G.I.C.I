"""Drawing service (M7.83-M7.86).

Every operation is scoped by the authenticated owner: another user's drawing id behaves exactly like
a missing one (M7.86, IDOR). Every PATCH/DELETE/reorder carries ``expected_version`` and bumps the
version (M7.84). Deletion is soft (M7.85). All schema checks live in ``validation``; the service
adds the checks that need the database: the instrument exists and a referenced layout belongs to
the caller.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.clock import Clock
from trading_platform.drawings.enums import DrawingScope, DrawingType
from trading_platform.drawings.models import ChartDrawing
from trading_platform.drawings.validation import (
    InvalidDrawingError,
    parse_drawing_type,
    validate_anchors,
    validate_geometry_options,
    validate_price_basis,
    validate_scope,
    validate_style,
    validate_text,
    validate_visibility,
    validate_z_index,
)
from trading_platform.indicators.layout_models import ChartIndicatorLayout
from trading_platform.instruments.models import Instrument

MAX_DRAWINGS_PER_INSTRUMENT = 1000
MAX_BATCH = 100


class DrawingError(Exception):
    """Base class for domain errors (mapped to API errors at the edge)."""


class DrawingNotFoundError(DrawingError):
    pass


class DrawingVersionConflictError(DrawingError):
    def __init__(self, drawing_id: uuid.UUID, current_version: int) -> None:
        super().__init__(f"drawing {drawing_id} is at version {current_version}")
        self.drawing_id = drawing_id
        self.current_version = current_version


@dataclass(frozen=True)
class DrawingView:
    drawing_id: uuid.UUID
    instrument_id: uuid.UUID
    layout_id: uuid.UUID | None
    chart_slot_id: str | None
    drawing_type: str
    scope: str
    pane_role: str
    anchors: list[dict[str, Any]]
    geometry_options: dict[str, Any]
    style: dict[str, Any]
    visibility: dict[str, Any]
    price_basis: str
    text: str | None
    locked: bool
    hidden: bool
    z_index: int
    version: int
    created_at: datetime
    updated_at: datetime


# the fields a PATCH may change; everything else (owner, instrument, type) is immutable
_PATCHABLE = (
    "anchors",
    "geometry_options",
    "style",
    "visibility",
    "text",
    "locked",
    "hidden",
    "z_index",
    "scope",
    "layout_id",
    "chart_slot_id",
    "price_basis",
)


def _view(row: ChartDrawing) -> DrawingView:
    options = dict(row.geometry_options)
    text = options.pop("text", None)
    return DrawingView(
        drawing_id=row.drawing_id,
        instrument_id=row.instrument_id,
        layout_id=row.layout_id,
        chart_slot_id=row.chart_slot_id,
        drawing_type=row.drawing_type,
        scope=row.scope,
        pane_role=row.pane_role,
        anchors=[dict(a) for a in row.anchors],
        geometry_options=options,
        style=dict(row.style),
        visibility=dict(row.visibility),
        price_basis=row.price_basis,
        text=text,
        locked=row.locked,
        hidden=row.hidden,
        z_index=row.z_index,
        version=row.version,
        created_at=row.created_at.astimezone(UTC),
        updated_at=row.updated_at.astimezone(UTC),
    )


class DrawingService:
    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock

    # -- reads ----------------------------------------------------------------------------------
    async def list_for_instrument(
        self,
        owner_id: uuid.UUID,
        instrument_id: uuid.UUID,
        *,
        layout_id: uuid.UUID | None = None,
        chart_slot_id: str | None = None,
    ) -> list[DrawingView]:
        """The drawings this view shows: GLOBAL_SYMBOL ones, plus the layout's LAYOUT_SYMBOL ones,
        plus this chart's CHART ones. A drawing on another instrument is never returned."""

        visible = [ChartDrawing.scope == DrawingScope.GLOBAL_SYMBOL.value]
        if layout_id is not None:
            visible.append(
                and_(
                    ChartDrawing.scope == DrawingScope.LAYOUT_SYMBOL.value,
                    ChartDrawing.layout_id == layout_id,
                )
            )
            if chart_slot_id is not None:
                visible.append(
                    and_(
                        ChartDrawing.scope == DrawingScope.CHART.value,
                        ChartDrawing.layout_id == layout_id,
                        ChartDrawing.chart_slot_id == chart_slot_id,
                    )
                )
        rows = (
            (
                await self._session.execute(
                    select(ChartDrawing)
                    .where(
                        ChartDrawing.owner_user_id == owner_id,
                        ChartDrawing.instrument_id == instrument_id,
                        ChartDrawing.deleted_at.is_(None),
                        or_(*visible),
                    )
                    .order_by(
                        ChartDrawing.z_index, ChartDrawing.created_at, ChartDrawing.drawing_id
                    )
                )
            )
            .scalars()
            .all()
        )
        return [_view(row) for row in rows]

    async def get(self, owner_id: uuid.UUID, drawing_id: uuid.UUID) -> DrawingView:
        return _view(await self._owned(owner_id, drawing_id))

    # -- writes ---------------------------------------------------------------------------------
    async def create(self, owner_id: uuid.UUID, fields: dict[str, Any]) -> DrawingView:
        drawing_type = parse_drawing_type(str(fields.get("drawing_type")))
        instrument_id = fields["instrument_id"]
        await self._require_instrument(instrument_id)
        scope, slot = validate_scope(
            str(fields.get("scope", DrawingScope.GLOBAL_SYMBOL.value)),
            fields.get("layout_id"),
            fields.get("chart_slot_id"),
        )
        await self._require_layout(owner_id, fields.get("layout_id"))
        await self._require_capacity(owner_id, instrument_id)
        options = validate_geometry_options(drawing_type, fields.get("geometry_options") or {})
        text = validate_text(drawing_type, fields.get("text"))
        if text is not None:
            options["text"] = text
        now = self._clock.now()
        row = ChartDrawing(
            owner_user_id=owner_id,
            instrument_id=instrument_id,
            layout_id=fields.get("layout_id"),
            chart_slot_id=slot,
            drawing_type=drawing_type.value,
            scope=scope.value,
            pane_role="PRICE",
            anchors=validate_anchors(drawing_type, fields.get("anchors")),
            geometry_options=options,
            style=validate_style(fields.get("style") or {}),
            visibility=validate_visibility(fields.get("visibility") or {}),
            price_basis=validate_price_basis(fields.get("price_basis", "RAW")),
            locked=bool(fields.get("locked", False)),
            hidden=bool(fields.get("hidden", False)),
            z_index=validate_z_index(
                fields.get("z_index", await self._next_z(owner_id, instrument_id))
            ),
            version=1,
            created_at=now,
            updated_at=now,
        )
        self._session.add(row)
        await self._session.flush()
        return _view(row)

    async def update(
        self,
        owner_id: uuid.UUID,
        drawing_id: uuid.UUID,
        *,
        expected_version: int,
        changes: dict[str, Any],
    ) -> DrawingView:
        row = await self._owned(owner_id, drawing_id, lock=True)
        self._check(row, expected_version)
        drawing_type = DrawingType(row.drawing_type)
        unknown = set(changes) - set(_PATCHABLE)
        if unknown:
            raise InvalidDrawingError(f"field(s) cannot be changed: {sorted(unknown)}")

        if "anchors" in changes:
            row.anchors = validate_anchors(drawing_type, changes["anchors"])
        options = dict(row.geometry_options)
        text = options.pop("text", None)
        if "geometry_options" in changes:
            options = validate_geometry_options(drawing_type, changes["geometry_options"])
        if "text" in changes:
            text = validate_text(drawing_type, changes["text"])
        if text is not None:
            options["text"] = text
        row.geometry_options = options
        if "style" in changes:
            row.style = validate_style(changes["style"])
        if "visibility" in changes:
            row.visibility = validate_visibility(changes["visibility"])
        if "price_basis" in changes:
            row.price_basis = validate_price_basis(changes["price_basis"])
        for flag in ("locked", "hidden"):
            if flag in changes:
                if not isinstance(changes[flag], bool):
                    raise InvalidDrawingError(f"{flag} must be a boolean")
                setattr(row, flag, changes[flag])
        if "z_index" in changes:
            row.z_index = validate_z_index(changes["z_index"])
        if {"scope", "layout_id", "chart_slot_id"} & set(changes):
            layout_id = changes.get("layout_id", row.layout_id)
            scope, slot = validate_scope(
                str(changes.get("scope", row.scope)),
                layout_id,
                changes.get("chart_slot_id", row.chart_slot_id),
            )
            await self._require_layout(owner_id, layout_id)
            row.scope, row.layout_id, row.chart_slot_id = scope.value, layout_id, slot
        self._touch(row)
        await self._session.flush()
        return _view(row)

    async def delete(
        self, owner_id: uuid.UUID, drawing_id: uuid.UUID, *, expected_version: int
    ) -> DrawingView:
        """Soft delete; returns the tombstone (its new version) so the change can be announced."""

        row = await self._owned(owner_id, drawing_id, lock=True)
        self._check(row, expected_version)
        row.deleted_at = self._clock.now()
        self._touch(row)
        await self._session.flush()
        return _view(row)

    async def reorder(
        self, owner_id: uuid.UUID, items: list[tuple[uuid.UUID, int, int]]
    ) -> list[DrawingView]:
        """Atomically set z_index for several drawings: ``(drawing_id, expected_version, z)``."""

        if not 1 <= len(items) <= MAX_BATCH or len({i[0] for i in items}) != len(items):
            raise InvalidDrawingError(f"reorder takes 1-{MAX_BATCH} distinct drawings")
        views: list[DrawingView] = []
        for drawing_id, expected_version, z_index in sorted(items, key=lambda item: str(item[0])):
            row = await self._owned(owner_id, drawing_id, lock=True)
            self._check(row, expected_version)
            row.z_index = validate_z_index(z_index)
            self._touch(row)
            views.append(_view(row))
        await self._session.flush()
        return views

    async def batch(
        self,
        owner_id: uuid.UUID,
        *,
        creates: list[dict[str, Any]],
        updates: list[tuple[uuid.UUID, int, dict[str, Any]]],
        deletes: list[tuple[uuid.UUID, int]],
    ) -> tuple[list[DrawingView], list[DrawingView], list[DrawingView]]:
        """All-or-nothing: the caller commits once, a raised error leaves nothing changed."""

        if len(creates) + len(updates) + len(deletes) > MAX_BATCH:
            raise InvalidDrawingError(f"a batch holds at most {MAX_BATCH} operations")
        touched = [u[0] for u in updates] + [d[0] for d in deletes]
        if len(touched) != len(set(touched)):
            raise InvalidDrawingError("a drawing may appear once per batch")
        created = [await self.create(owner_id, fields) for fields in creates]
        updated = [
            await self.update(owner_id, drawing_id, expected_version=version, changes=changes)
            for drawing_id, version, changes in updates
        ]
        deleted = [
            await self.delete(owner_id, drawing_id, expected_version=version)
            for drawing_id, version in deletes
        ]
        return created, updated, deleted

    # -- helpers --------------------------------------------------------------------------------
    async def _owned(
        self, owner_id: uuid.UUID, drawing_id: uuid.UUID, *, lock: bool = False
    ) -> ChartDrawing:
        statement = select(ChartDrawing).where(
            ChartDrawing.drawing_id == drawing_id,
            ChartDrawing.owner_user_id == owner_id,
            ChartDrawing.deleted_at.is_(None),
        )
        if lock:
            statement = statement.with_for_update()
        row = (await self._session.execute(statement)).scalar_one_or_none()
        if row is None:
            raise DrawingNotFoundError(str(drawing_id))
        return row

    async def _require_instrument(self, instrument_id: uuid.UUID) -> None:
        found = (
            await self._session.execute(
                select(Instrument.instrument_id).where(Instrument.instrument_id == instrument_id)
            )
        ).scalar_one_or_none()
        if found is None:
            raise InvalidDrawingError("the instrument does not exist")

    async def _require_layout(self, owner_id: uuid.UUID, layout_id: object) -> None:
        if layout_id is None:
            return
        found = (
            await self._session.execute(
                select(ChartIndicatorLayout.layout_id).where(
                    ChartIndicatorLayout.layout_id == layout_id,
                    ChartIndicatorLayout.owner_user_id == owner_id,
                    ChartIndicatorLayout.archived_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if found is None:  # someone else's layout looks exactly like a missing one
            raise InvalidDrawingError("the layout does not exist")

    async def _require_capacity(self, owner_id: uuid.UUID, instrument_id: uuid.UUID) -> None:
        count = (
            await self._session.execute(
                select(func.count()).where(
                    ChartDrawing.owner_user_id == owner_id,
                    ChartDrawing.instrument_id == instrument_id,
                    ChartDrawing.deleted_at.is_(None),
                )
            )
        ).scalar_one()
        if count >= MAX_DRAWINGS_PER_INSTRUMENT:
            raise InvalidDrawingError(
                f"at most {MAX_DRAWINGS_PER_INSTRUMENT} drawings per instrument are allowed"
            )

    async def _next_z(self, owner_id: uuid.UUID, instrument_id: uuid.UUID) -> int:
        top = (
            await self._session.execute(
                select(func.max(ChartDrawing.z_index)).where(
                    ChartDrawing.owner_user_id == owner_id,
                    ChartDrawing.instrument_id == instrument_id,
                    ChartDrawing.deleted_at.is_(None),
                )
            )
        ).scalar_one()
        return 0 if top is None else top + 1

    def _touch(self, row: ChartDrawing) -> None:
        row.version += 1
        row.updated_at = self._clock.now()

    @staticmethod
    def _check(row: ChartDrawing, expected: int) -> None:
        if row.version != expected:
            raise DrawingVersionConflictError(row.drawing_id, row.version)
