"""Indicator layout service (M6.171-M6.172, M6.189, M6.191-M6.199).

Every operation is scoped by the authenticated owner: another user's layout id behaves exactly like
a missing one. Every mutation carries ``expected_version`` and bumps the layout version, so two
tabs cannot silently delete or reorder each other's indicators (M6.195). Parameters are validated by
the registry, style only by a small presentation-key allow-list: nothing that changes a calculation
can hide in style (M6.172, M6.199).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.clock import Clock
from trading_platform.indicators.kernels import IndicatorParameterError
from trading_platform.indicators.layout_models import ChartIndicatorInstance, ChartIndicatorLayout
from trading_platform.indicators.registry import ALGORITHMS, normalize_parameters

MAX_INSTANCES_PER_LAYOUT = 20  # M6.189: a bounded number of panes
MAX_LAYOUTS_PER_OWNER = 50
MAX_NAME_CHARS = 100

# M6.172: presentation only. A key outside this list is refused, not stored.
STYLE_KEYS: dict[str, type | tuple[type, ...]] = {
    "color": str,
    "line_width": int,
    "line_style": str,
    "positive_color": str,
    "negative_color": str,
    "hidden_outputs": list,
    "reference_lines": list,
    "pane_height_ratio": (int, float),
}
PANE_RATIO_BOUNDS = (0.1, 0.6)


class LayoutError(Exception):
    """Base class for domain errors (mapped to API errors at the edge)."""


class LayoutNotFoundError(LayoutError):
    pass


class InstanceNotFoundError(LayoutError):
    pass


class LayoutVersionConflictError(LayoutError):
    def __init__(self, current_version: int) -> None:
        super().__init__(f"layout is at version {current_version}")
        self.current_version = current_version


class InvalidLayoutError(LayoutError):
    """A name, indicator, parameter, style or ordering is invalid (never silently corrected)."""


@dataclass(frozen=True)
class InstanceView:
    instance_id: uuid.UUID
    indicator_id: str
    parameters: dict[str, Any]
    style: dict[str, Any]
    pane_order: int
    visible: bool
    collapsed: bool


@dataclass(frozen=True)
class LayoutView:
    layout_id: uuid.UUID
    name: str
    is_default: bool
    version: int
    instances: tuple[InstanceView, ...]


def clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not 1 <= len(name) <= MAX_NAME_CHARS:
        raise InvalidLayoutError(f"the name must be 1-{MAX_NAME_CHARS} characters")
    return name


def validate_style(style: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in style.items():
        expected = STYLE_KEYS.get(key)
        if expected is None:
            raise InvalidLayoutError(f"style key {key!r} is not a presentation setting")
        if isinstance(value, bool) or not isinstance(value, expected):
            raise InvalidLayoutError(f"style {key!r} has the wrong type")
        if isinstance(value, str) and len(value) > 40:
            raise InvalidLayoutError(f"style {key!r} is too long")
        if isinstance(value, list) and (
            len(value) > 20 or not all(isinstance(v, str | int | float) for v in value)
        ):
            raise InvalidLayoutError(f"style {key!r} must be a short list of scalars")
        if key == "pane_height_ratio":
            low, high = PANE_RATIO_BOUNDS
            if not isinstance(value, int | float) or not low <= float(value) <= high:
                raise InvalidLayoutError(f"pane_height_ratio must be within {low}-{high}")
        clean[key] = value
    return clean


def validate_instance(indicator_id: str, parameters: dict[str, Any]) -> dict[str, Any]:
    definition = ALGORITHMS.get(indicator_id)
    if definition is None:
        raise InvalidLayoutError(f"unknown indicator {indicator_id!r}")
    try:
        # a price source is part of the mathematics and lives in the parameters here
        rest = {k: v for k, v in parameters.items() if k != "source"}
        cleaned: dict[str, Any] = dict(normalize_parameters(definition, rest))
    except IndicatorParameterError as exc:
        raise InvalidLayoutError(str(exc)) from exc
    source = parameters.get("source")
    if source is not None:
        if definition.default_source is None:
            raise InvalidLayoutError(f"{indicator_id} does not take a price source")
        cleaned["source"] = str(source)
    return cleaned


class LayoutService:
    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock

    # -- layouts --------------------------------------------------------------------------------
    async def list_layouts(self, owner_id: uuid.UUID) -> list[LayoutView]:
        rows = (
            (
                await self._session.execute(
                    select(ChartIndicatorLayout)
                    .where(
                        ChartIndicatorLayout.owner_user_id == owner_id,
                        ChartIndicatorLayout.archived_at.is_(None),
                    )
                    .order_by(ChartIndicatorLayout.created_at, ChartIndicatorLayout.layout_id)
                )
            )
            .scalars()
            .all()
        )
        return [await self._view(row) for row in rows]

    async def create(
        self, owner_id: uuid.UUID, raw_name: str, *, is_default: bool = False
    ) -> LayoutView:
        name = clean_name(raw_name)
        count = (
            await self._session.execute(
                select(func.count()).where(
                    ChartIndicatorLayout.owner_user_id == owner_id,
                    ChartIndicatorLayout.archived_at.is_(None),
                )
            )
        ).scalar_one()
        if count >= MAX_LAYOUTS_PER_OWNER:
            raise InvalidLayoutError(f"at most {MAX_LAYOUTS_PER_OWNER} layouts are allowed")
        now = self._clock.now()
        if is_default:
            await self._clear_default(owner_id)
        layout = ChartIndicatorLayout(
            owner_user_id=owner_id,
            name=name,
            is_default=is_default,
            version=1,
            created_at=now,
            updated_at=now,
        )
        self._session.add(layout)
        await self._flush()
        return await self._view(layout)

    async def get(self, owner_id: uuid.UUID, layout_id: uuid.UUID) -> LayoutView:
        return await self._view(await self._owned(owner_id, layout_id))

    async def default_layout(self, owner_id: uuid.UUID) -> LayoutView | None:
        """The layout that follows the user across instruments. None until the user makes one:
        the first use is an EMPTY layout, RSI/MACD are never added automatically (M6.197)."""

        layout = (
            await self._session.execute(
                select(ChartIndicatorLayout).where(
                    ChartIndicatorLayout.owner_user_id == owner_id,
                    ChartIndicatorLayout.is_default.is_(True),
                    ChartIndicatorLayout.archived_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        return None if layout is None else await self._view(layout)

    async def update(
        self,
        owner_id: uuid.UUID,
        layout_id: uuid.UUID,
        *,
        expected_version: int,
        name: str | None = None,
        is_default: bool | None = None,
    ) -> LayoutView:
        layout = await self._owned(owner_id, layout_id, lock=True)
        self._check(layout, expected_version)
        if name is not None:
            layout.name = clean_name(name)
        if is_default is not None and is_default != layout.is_default:
            if is_default:
                await self._clear_default(owner_id)
            layout.is_default = is_default
        self._touch(layout)
        await self._flush()
        return await self._view(layout)

    async def archive(
        self, owner_id: uuid.UUID, layout_id: uuid.UUID, *, expected_version: int
    ) -> None:
        layout = await self._owned(owner_id, layout_id, lock=True)
        self._check(layout, expected_version)
        layout.archived_at = self._clock.now()
        layout.is_default = False
        self._touch(layout)
        await self._flush()

    # -- instances ------------------------------------------------------------------------------
    async def add_instance(
        self,
        owner_id: uuid.UUID,
        layout_id: uuid.UUID,
        *,
        expected_version: int,
        indicator_id: str,
        parameters: dict[str, Any],
        style: dict[str, Any] | None = None,
        visible: bool = True,
    ) -> LayoutView:
        layout = await self._owned(owner_id, layout_id, lock=True)
        self._check(layout, expected_version)
        cleaned = validate_instance(indicator_id, parameters)
        cleaned_style = validate_style(style or {})
        existing = await self._instances(layout_id)
        if len(existing) >= MAX_INSTANCES_PER_LAYOUT:
            raise InvalidLayoutError(f"at most {MAX_INSTANCES_PER_LAYOUT} indicators per layout")
        now = self._clock.now()
        self._session.add(
            ChartIndicatorInstance(
                layout_id=layout_id,
                indicator_id=indicator_id,
                parameters=cleaned,
                style=cleaned_style,
                pane_order=(existing[-1].pane_order + 1) if existing else 0,
                visible=visible,
                collapsed=False,
                created_at=now,
                updated_at=now,
            )
        )
        self._touch(layout)
        await self._flush()
        return await self._view(layout)

    async def update_instance(
        self,
        owner_id: uuid.UUID,
        layout_id: uuid.UUID,
        instance_id: uuid.UUID,
        *,
        expected_version: int,
        parameters: dict[str, Any] | None = None,
        style: dict[str, Any] | None = None,
        visible: bool | None = None,
        collapsed: bool | None = None,
    ) -> LayoutView:
        layout = await self._owned(owner_id, layout_id, lock=True)
        self._check(layout, expected_version)
        instance = await self._instance(layout_id, instance_id)
        if parameters is not None:
            instance.parameters = validate_instance(instance.indicator_id, parameters)
        if style is not None:
            instance.style = validate_style(style)
        if visible is not None:
            instance.visible = visible
        if collapsed is not None:
            instance.collapsed = collapsed
        instance.updated_at = self._clock.now()
        self._touch(layout)
        await self._flush()
        return await self._view(layout)

    async def remove_instance(
        self,
        owner_id: uuid.UUID,
        layout_id: uuid.UUID,
        instance_id: uuid.UUID,
        *,
        expected_version: int,
    ) -> LayoutView:
        layout = await self._owned(owner_id, layout_id, lock=True)
        self._check(layout, expected_version)
        await self._session.delete(await self._instance(layout_id, instance_id))
        self._touch(layout)
        await self._flush()
        return await self._view(layout)

    async def reorder(
        self,
        owner_id: uuid.UUID,
        layout_id: uuid.UUID,
        instance_ids: list[uuid.UUID],
        *,
        expected_version: int,
    ) -> LayoutView:
        layout = await self._owned(owner_id, layout_id, lock=True)
        self._check(layout, expected_version)
        existing = {i.instance_id: i for i in await self._instances(layout_id)}
        if len(instance_ids) != len(set(instance_ids)) or set(instance_ids) != set(existing):
            raise InvalidLayoutError("the order must list every indicator of the layout once")
        for position, instance_id in enumerate(instance_ids):
            existing[instance_id].pane_order = position
        self._touch(layout)
        await self._flush()
        return await self._view(layout)

    # -- helpers --------------------------------------------------------------------------------
    async def _owned(
        self, owner_id: uuid.UUID, layout_id: uuid.UUID, *, lock: bool = False
    ) -> ChartIndicatorLayout:
        statement = select(ChartIndicatorLayout).where(
            ChartIndicatorLayout.layout_id == layout_id,
            ChartIndicatorLayout.owner_user_id == owner_id,
            ChartIndicatorLayout.archived_at.is_(None),
        )
        if lock:
            statement = statement.with_for_update()
        layout = (await self._session.execute(statement)).scalar_one_or_none()
        if layout is None:
            raise LayoutNotFoundError(str(layout_id))
        return layout

    async def _instances(self, layout_id: uuid.UUID) -> list[ChartIndicatorInstance]:
        return list(
            (
                await self._session.execute(
                    select(ChartIndicatorInstance)
                    .where(ChartIndicatorInstance.layout_id == layout_id)
                    .order_by(ChartIndicatorInstance.pane_order, ChartIndicatorInstance.created_at)
                )
            )
            .scalars()
            .all()
        )

    async def _instance(
        self, layout_id: uuid.UUID, instance_id: uuid.UUID
    ) -> ChartIndicatorInstance:
        instance = (
            await self._session.execute(
                select(ChartIndicatorInstance).where(
                    ChartIndicatorInstance.layout_id == layout_id,
                    ChartIndicatorInstance.instance_id == instance_id,
                )
            )
        ).scalar_one_or_none()
        if instance is None:
            raise InstanceNotFoundError(str(instance_id))
        return instance

    async def _clear_default(self, owner_id: uuid.UUID) -> None:
        for layout in (
            (
                await self._session.execute(
                    select(ChartIndicatorLayout)
                    .where(
                        ChartIndicatorLayout.owner_user_id == owner_id,
                        ChartIndicatorLayout.is_default.is_(True),
                        ChartIndicatorLayout.archived_at.is_(None),
                    )
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        ):
            layout.is_default = False
            self._touch(layout)
        await self._session.flush()

    def _touch(self, layout: ChartIndicatorLayout) -> None:
        layout.version += 1
        layout.updated_at = self._clock.now()

    @staticmethod
    def _check(layout: ChartIndicatorLayout, expected: int) -> None:
        if layout.version != expected:
            raise LayoutVersionConflictError(layout.version)

    async def _flush(self) -> None:
        try:
            await self._session.flush()
        except IntegrityError as exc:  # e.g. two concurrent default layouts
            await self._session.rollback()
            raise InvalidLayoutError("the change conflicts with another one; reload") from exc

    async def _view(self, layout: ChartIndicatorLayout) -> LayoutView:
        return LayoutView(
            layout.layout_id,
            layout.name,
            layout.is_default,
            layout.version,
            tuple(
                InstanceView(
                    i.instance_id,
                    i.indicator_id,
                    dict(i.parameters),
                    dict(i.style),
                    i.pane_order,
                    i.visible,
                    i.collapsed,
                )
                for i in await self._instances(layout.layout_id)
            ),
        )
