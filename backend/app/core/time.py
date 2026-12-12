"""UTC helpers. PostgreSQL returns aware datetimes; SQLite (tests) returns naive ones."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# For API schemas: always serialized with an explicit offset, so browsers don't guess.
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
