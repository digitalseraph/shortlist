"""Rate-limit pauses: strike backoff, Retry-After, quota resets, and the store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from shortlist.sources._ratelimit import (
    RateLimitHit,
    clock,
    next_utc_midnight,
    parse_retry_after,
)
from shortlist.store import pauses
from shortlist.store.db import migrate

NOW = datetime(2026, 12, 14, 18, 30, tzinfo=UTC)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "db.sqlite"
    migrate(path)
    return path


@pytest.mark.parametrize(("strikes", "hours"), [(1, 2), (2, 6), (3, 24), (7, 24)])
def test_backoff_grows_with_strikes(strikes: int, hours: int) -> None:
    assert pauses.pause_until(strikes, NOW) == NOW + timedelta(hours=hours)


def test_longer_retry_after_wins_over_backoff() -> None:
    assert pauses.pause_until(1, NOW, retry_after=3 * 3600) == NOW + timedelta(hours=3)
    assert pauses.pause_until(1, NOW, retry_after=60) == NOW + timedelta(hours=2)


def test_fixed_until_replaces_backoff_unless_retry_after_is_longer() -> None:
    midnight = next_utc_midnight(NOW)
    assert pauses.pause_until(3, NOW, until=midnight) == midnight
    later = pauses.pause_until(1, NOW, until=midnight, retry_after=10 * 3600)
    assert later == NOW + timedelta(hours=10)


def test_retry_after_reads_seconds_and_http_dates() -> None:
    assert parse_retry_after("120") == 120.0
    assert parse_retry_after("Mon, 14 Dec 2026 19:00:00 GMT", now=NOW) == 1800.0
    assert parse_retry_after("Mon, 14 Dec 2026 18:00:00 GMT", now=NOW) == 0.0  # already past
    assert parse_retry_after("soon") is None
    assert parse_retry_after(None) is None


def test_next_utc_midnight() -> None:
    assert next_utc_midnight(NOW) == datetime(2026, 12, 15, tzinfo=UTC)
    # 7:30 PM in New York is already 00:30 the next day in UTC.
    eastern = datetime(2026, 12, 14, 19, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert next_utc_midnight(eastern) == datetime(2026, 12, 16, tzinfo=UTC)


def test_clock_is_local_and_names_another_day(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        assert clock(datetime(2026, 12, 14, 13, 15, tzinfo=UTC), now=NOW) == "1:15 PM"
        assert clock(datetime(2026, 12, 15, 0, 5, tzinfo=UTC), now=NOW) == "Dec 15, 12:05 AM"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_each_429_in_a_row_adds_a_strike(db: Path) -> None:
    first = pauses.pause(db, "workday", "acme/x", label="Acme", now=NOW)
    assert (first.strikes, first.until) == (1, NOW + timedelta(hours=2))

    later = NOW + timedelta(hours=3)
    second = pauses.pause(db, "workday", "acme/x", label="Acme", now=later)
    assert (second.strikes, second.until) == (2, later + timedelta(hours=6))
    assert second.reason == "rate limited"


def test_active_pauses_only_lists_running_ones(db: Path) -> None:
    pauses.pause(db, "workday", "acme/x", label="Acme", now=NOW)
    pauses.pause(db, "icims", "careers-x.icims.com", now=NOW)

    assert set(pauses.active_pauses(db, "workday", now=NOW)) == {"acme/x"}
    assert pauses.active_pauses(db, "workday", now=NOW + timedelta(hours=2, seconds=1)) == {}
    assert set(pauses.all_active_pauses(db, now=NOW)) == {"workday", "icims"}


def test_clear_pause_ends_it_but_keeps_strikes(db: Path) -> None:
    pauses.pause(db, "workday", "acme/x", now=NOW)
    pauses.clear_pause(db, "workday", "acme/x", now=NOW)
    assert pauses.active_pauses(db, "workday", now=NOW) == {}

    again = pauses.pause(db, "workday", "acme/x", now=NOW)
    assert again.strikes == 2


def test_record_outcomes_pauses_hits_and_resets_clean_targets(db: Path) -> None:
    pauses.pause(db, "workday", "clean/x", now=NOW - timedelta(days=1))
    pauses.pause(db, "workday", "clean/x", now=NOW - timedelta(days=1))

    new = pauses.record_outcomes(
        db,
        "workday",
        {"busy/x": RateLimitHit(label="Busy", retry_after=None), "clean/x": None},
        now=NOW,
    )

    assert [(p.target, p.label, p.strikes) for p in new] == [("busy/x", "Busy", 1)]
    # The clean target starts over: its next 429 is strike 1 again.
    assert pauses.pause(db, "workday", "clean/x", now=NOW).strikes == 1


def test_quota_hit_pauses_until_its_reset(db: Path) -> None:
    midnight = next_utc_midnight(NOW)
    [p] = pauses.record_outcomes(db, "jooble", {"": RateLimitHit(until=midnight)}, now=NOW)
    assert (p.target, p.until) == ("", midnight)
    assert pauses.describe(p, skipping=True).startswith("jooble: paused until ")


@pytest.mark.parametrize("header", ["9" * 400, "inf", "999999999999"])
def test_retry_after_is_capped_and_finite(header: str) -> None:
    """A hostile or broken Retry-After must not overflow the pause time."""
    import math

    from shortlist.sources._ratelimit import MAX_RETRY_AFTER_S, parse_retry_after

    value = parse_retry_after(header)
    assert value is None or (math.isfinite(value) and value <= MAX_RETRY_AFTER_S)
