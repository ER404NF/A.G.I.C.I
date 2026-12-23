"""Provider keys from the app (ADR-0103): owner only, write-only.

No response carries a value, not even part of one; ``configured`` is all that can be read back.
Saving works only in the installed app. A development checkout keeps its ``.env``, which the
owner edits and this server never writes.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.core.config import (
    Settings,
    get_settings,
    provider_credentials_present,
    writable_settings_file,
)
from trading_platform.db.models.user import User
from trading_platform.meta import provider_keys
from trading_platform.meta.provider_keys import InvalidKeyValue, KeySet, offered

router = APIRouter(prefix="/setup/keys", tags=["setup"])


class KeyFieldOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    secret: bool
    configured: bool


class KeySetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    fields: list[KeyFieldOut]


class SetupKeysOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    desktop: bool
    items: list[KeySetOut]


class SetupKeysIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, SecretStr] = Field(min_length=1, max_length=8)


class KeysChangedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restart_required: Literal[True] = True


@router.get("", response_model=SetupKeysOut)
async def list_keys(
    response: Response,
    _owner: Annotated[User, Depends(require_owner)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupKeysOut:
    response.headers["Cache-Control"] = "no-store"
    present = provider_credentials_present([f.name for s in offered().values() for f in s.fields])
    return SetupKeysOut(
        desktop=settings.desktop_mode,
        items=[
            KeySetOut(
                id=key_set.id,
                fields=[
                    KeyFieldOut(
                        name=field.name,
                        label=field.label,
                        secret=field.secret,
                        configured=present[field.name],
                    )
                    for field in key_set.fields
                ],
            )
            for key_set in offered().values()
        ],
    )


def _key_set(key_set_id: str, settings: Settings) -> KeySet:
    key_set = offered().get(key_set_id)
    if key_set is None or not settings.desktop_mode:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Not found.")
    return key_set


async def _record(
    session: AsyncSession,
    event: AuditEventName,
    key_set: KeySet,
    auth: AuthenticatedSession,
    clock: Clock,
    client: ClientInfo,
) -> None:
    """Which connection was changed and by whom; the values are never part of it."""

    AuditRepository(session).add(
        build_audit_event(
            event,
            occurred_at=clock.now(),
            outcome="success",
            severity="info",
            actor_type="user",
            actor_user_id=auth.user.id,
            request_id=client.request_id,
            resource_type="provider_keys",
            resource_id=key_set.id,
        )
    )
    await session.commit()


@router.post("/{key_set_id}", response_model=KeysChangedOut)
async def save_keys(
    key_set_id: str,
    body: SetupKeysIn,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> KeysChangedOut:
    key_set = _key_set(key_set_id, settings)
    try:
        values = provider_keys.validate(
            key_set, {name: value.get_secret_value() for name, value in body.values.items()}
        )
    except InvalidKeyValue as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from None
    present = provider_credentials_present([field.name for field in key_set.fields])
    if any(field.name not in values and not present[field.name] for field in key_set.fields):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Fill in every field of this connection.")
    await asyncio.to_thread(provider_keys.save, writable_settings_file(), values)
    await _record(session, AuditEventName.SETUP_KEYS_SAVED, key_set, auth, clock, client)
    return KeysChangedOut()


@router.post("/{key_set_id}/remove", response_model=KeysChangedOut)
async def remove_keys(
    key_set_id: str,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> KeysChangedOut:
    key_set = _key_set(key_set_id, settings)
    await asyncio.to_thread(provider_keys.remove, writable_settings_file(), key_set)
    await _record(session, AuditEventName.SETUP_KEYS_REMOVED, key_set, auth, clock, client)
    return KeysChangedOut()
