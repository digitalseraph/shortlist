"""Shared pieces for sources that get rate limited (HTTP 429).

A source that hits a 429 gives up on that target quickly and reports it; the
fetch loop then pauses the target (see shortlist.store.pauses) so later
searches skip it until the pause runs out.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx


class RateLimited(Exception):  # noqa: N818 - reads as the outcome, like RunCancelled
    """A target still answered 429 after its one retry."""

    def __init__(self, target: str, retry_after: float | None = None) -> None:
        super().__init__(f"{target or 'source'} is rate limited")
        self.target = target
        self.retry_after = retry_after


@dataclass(frozen=True)
class RateLimitHit:
    """A 429 one fetch ran into, for the fetch loop to turn into a pause.

    `until` is a fixed reset time (a daily quota); without it the pause
    length grows with each 429 in a row. A longer `retry_after` always wins.
    """

    label: str = ""
    retry_after: float | None = None  # seconds the server asked for
    until: datetime | None = None


# The server sets Retry-After; a huge or broken value must not overflow a
# datetime (that would abort the whole search) or pause a source for years.
MAX_RETRY_AFTER_S = 7 * 24 * 3600.0


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Seconds from a Retry-After header (delta-seconds or an HTTP-date), at most a week."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        # Compare as text length first: float() of 400 digits is inf.
        seconds = MAX_RETRY_AFTER_S if len(value) > 9 else float(value)
        return min(seconds, MAX_RETRY_AFTER_S)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    seconds = (when - (now or datetime.now(UTC))).total_seconds()
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_S)


def retry_after(response: httpx.Response) -> float | None:
    return parse_retry_after(response.headers.get("Retry-After"))


def next_utc_midnight(now: datetime | None = None) -> datetime:
    """When a daily quota that resets at 00:00 UTC comes back."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


def clock(when: datetime, *, now: datetime | None = None) -> str:
    """Local time people read at a glance: "1:15 PM", or "Dec 15, 1:15 PM" on another day."""
    local = when.astimezone()
    today = (now or datetime.now(UTC)).astimezone().date()
    time_of_day = f"{local.hour % 12 or 12}:{local:%M} {local:%p}"
    if local.date() == today:
        return time_of_day
    return f"{local:%b} {local.day}, {time_of_day}"
