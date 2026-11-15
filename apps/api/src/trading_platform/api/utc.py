"""One spelling for an instant in API output."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator

# PostgreSQL hands timestamps back in the session's zone; the API always speaks UTC, so the same
# instant has one spelling whatever machine the database runs on.
UtcDatetime = Annotated[datetime, AfterValidator(lambda value: value.astimezone(UTC))]
