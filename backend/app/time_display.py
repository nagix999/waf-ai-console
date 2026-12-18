"""Korean time at presentation boundaries. Persistence and calculations stay in UTC."""
from datetime import UTC, datetime, timedelta, timezone
from typing import Annotated

from pydantic import PlainSerializer

KST = timezone(timedelta(hours=9), "KST")


def as_kst(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    # SQLite returns our UTC timestamps without their original offset.
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(KST)


# Only response timestamps use this annotation. Keep Python-mode values intact.
ResponseTime = Annotated[datetime, PlainSerializer(as_kst, return_type=datetime, when_used="json")]


def display_times(value):
    """Format runtime metrics without guessing the meaning of arbitrary strings."""
    if isinstance(value, datetime):
        return as_kst(value)
    if isinstance(value, dict):
        return {key: display_times(item) for key, item in value.items()}
    if isinstance(value, list):
        return [display_times(item) for item in value]
    return value
