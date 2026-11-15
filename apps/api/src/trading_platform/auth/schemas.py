"""Request/response models for the auth endpoints (M1.8.8).

Source: spec/milestones/M01.md, M1.8.8 (Login endpoints).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    # `SecretStr` so a stray `repr()`/log line of the request never
    # prints the password (M1.6.4).
    password: SecretStr = Field(min_length=1, max_length=1024)


class UserOut(BaseModel):
    """Non-sensitive identity only — never the hash or session details."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    email: str
    is_owner: bool


class LoginResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: UserOut
