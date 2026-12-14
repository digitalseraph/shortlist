"""Rate-limit pauses: which source targets to leave alone, and until when.

A target is a Workday site, an iCIMS portal, or "" for a whole source. Each
429 in a row is a strike, and the pause grows with them; a fetch of the target
without a 429 removes its row, strikes and all. This sits next to the
source-wide 24 h cooldown in `sources.cooldown_until`, which scrapers use when
a site blocks them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shortlist.sources._ratelimit import RateLimitHit, clock
from shortlist.store.db import _parse_dt, _utc_iso, connect

# Pause length by strike count; the last applies to every later strike.
BACKOFF = (timedelta(hours=2), timedelta(hours=6), timedelta(hours=24))
RATE_LIMITED = "rate limited"


@dataclass(frozen=True)
class Pause:
    source: str
    target: str
    label: str
    until: datetime
    strikes: int
    reason: str


def describe(p: Pause, *, skipping: bool = False) -> str:
    """A run log line: "workday: Philips paused until 1:15 PM (rate limited)"."""
    target = f"{p.label or p.target} " if p.target else ""
    line = f"{p.source}: {target}paused until {clock(p.until)} ({p.reason})"
    return f"{line}; skipping" if skipping else line


def backoff(strikes: int) -> timedelta:
    return BACKOFF[min(max(strikes, 1), len(BACKOFF)) - 1]


def pause_until(
    strikes: int,
    now: datetime,
    *,
    retry_after: float | None = None,
    until: datetime | None = None,
) -> datetime:
    """A fixed `until` (daily quota) or the strike backoff, unless the server's
    Retry-After asks for longer."""
    end = until or now + backoff(strikes)
    if retry_after is not None:
        end = max(end, now + timedelta(seconds=retry_after))
    return end


def pause(
    path: Path,
    source: str,
    target: str,
    *,
    reason: str = RATE_LIMITED,
    label: str = "",
    retry_after: float | None = None,
    until: datetime | None = None,
    now: datetime | None = None,
) -> Pause:
    """Add a strike to the target and pause it; returns the new pause."""
    now = now or datetime.now(UTC)
    with connect(path) as conn:
        row = conn.execute(
            "SELECT strikes FROM pauses WHERE source = ? AND target = ?", (source, target)
        ).fetchone()
        strikes = (row[0] if row else 0) + 1
        end = pause_until(strikes, now, retry_after=retry_after, until=until)
        conn.execute(
            """
            INSERT INTO pauses (source, target, label, until, strikes, reason)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (source, target) DO UPDATE SET
                label = excluded.label, until = excluded.until,
                strikes = excluded.strikes, reason = excluded.reason
            """,
            (source, target, label, _utc_iso(end), strikes, reason),
        )
    return Pause(source, target, label, _parse_dt(_utc_iso(end)) or end, strikes, reason)


def clear_pause(path: Path, source: str, target: str, *, now: datetime | None = None) -> None:
    """End a pause now ("Try now"). Strikes stay, so a fresh 429 pauses longer."""
    with connect(path) as conn:
        conn.execute(
            "UPDATE pauses SET until = ? WHERE source = ? AND target = ?",
            (_utc_iso(now or datetime.now(UTC)), source, target),
        )


def reset_strikes(path: Path, source: str, target: str) -> None:
    """The target was fetched without a 429: forget its pause history."""
    with connect(path) as conn:
        conn.execute("DELETE FROM pauses WHERE source = ? AND target = ?", (source, target))


def all_active_pauses(path: Path, *, now: datetime | None = None) -> dict[str, list[Pause]]:
    """Every running pause, by source, for the Sources page."""
    now = now or datetime.now(UTC)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT source, target, label, until, strikes, reason FROM pauses "
            "WHERE until > ? ORDER BY source, label, target",
            (_utc_iso(now),),
        ).fetchall()
    out: dict[str, list[Pause]] = {}
    for source, target, label, until, strikes, reason in rows:
        end = _parse_dt(until) or now
        out.setdefault(source, []).append(Pause(source, target, label, end, strikes, reason))
    return out


def active_pauses(path: Path, source: str, *, now: datetime | None = None) -> dict[str, Pause]:
    """One source's running pauses, by target."""
    return {p.target: p for p in all_active_pauses(path, now=now).get(source, [])}


def record_outcomes(
    path: Path,
    source: str,
    outcomes: Mapping[str, RateLimitHit | None],
    *,
    now: datetime | None = None,
) -> list[Pause]:
    """Save what one fetch found: pause each rate-limited target, reset the
    strikes of each one searched cleanly. Returns the new pauses."""
    new: list[Pause] = []
    for target, hit in outcomes.items():
        if hit is None:
            reset_strikes(path, source, target)
            continue
        new.append(
            pause(
                path,
                source,
                target,
                label=hit.label,
                retry_after=hit.retry_after,
                until=hit.until,
                now=now,
            )
        )
    return new
