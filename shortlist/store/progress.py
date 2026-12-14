"""Per-source progress of a fetch run, shown as progress bars on the Jobs page.

The job search engine (`shortlist.fetching`, used by the web/TUI worker and
the CLI) keeps one row per configured source in `task_progress` through a
`FetchProgress`. Sources run at once, so several rows move together; only
the search's calling thread writes them. Progress is a nicety: a failed
write is logged and the search goes on.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from shortlist.sources._ratelimit import clock
from shortlist.store.db import connect

logger = logging.getLogger(__name__)

STATES = ("queued", "running", "done", "skipped", "failed", "stopped")
FINAL = frozenset({"done", "skipped", "failed", "stopped"})

# Seconds between writes for one source; the final state is always written.
WRITE_INTERVAL = 0.5

_COLUMNS = "source, position, state, done, total, label, jobs, updated_at"

# Why a source did not run, or stopped, in the words its row shows.
COOLED = "Skipped: cooling down after the site blocked a search"
BLOCKED = "The site blocked the search. Trying again in 24 hours."
_ERROR_CHARS = 120


def paused_label(until: datetime) -> str:
    return f"Skipped: paused until {clock(until)} after too many requests"


def error_label(exc: BaseException) -> str:
    """A short, one-line reason for a failed source."""
    text = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
    return text if len(text) <= _ERROR_CHARS else text[: _ERROR_CHARS - 1] + "…"


@dataclass(frozen=True)
class SourceProgress:
    source: str
    position: int
    state: str = "queued"
    done: int = 0
    total: int | None = None  # None: not known yet
    label: str = ""
    jobs: int = 0
    updated_at: str = ""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def queue(db_path: Path, run_id: int, sources: Sequence[str]) -> None:
    """Insert every source of a run as queued, in the order they will run."""
    now = _now()
    with connect(db_path) as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO task_progress (run_id, source, position, state, updated_at) "
            "VALUES (?, ?, ?, 'queued', ?)",
            [(run_id, name, i, now) for i, name in enumerate(sources)],
        )


def save(db_path: Path, run_id: int, row: SourceProgress) -> None:
    """Write one source's current progress."""
    if row.state not in STATES:
        raise ValueError(f"unknown progress state {row.state!r}")
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE task_progress SET state = ?, done = ?, total = ?, label = ?, jobs = ?, "
            "updated_at = ? WHERE run_id = ? AND source = ?",
            (row.state, row.done, row.total, row.label, row.jobs, _now(), run_id, row.source),
        )


def for_run(db_path: Path, run_id: int) -> list[SourceProgress]:
    """A run's sources in the order they run; empty for runs without progress."""
    with connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM task_progress WHERE run_id = ? ORDER BY position",
            (run_id,),
        ).fetchall()
    return [SourceProgress(*row) for row in rows]


class FetchProgress:
    """One fetch run's progress, kept in the database as the run goes.

    Step and job updates for a source are written at most once every
    `interval` seconds; starting and finishing a source are written at once.
    With no `run_id` (work outside a recorded run) nothing is written.
    """

    def __init__(
        self,
        db_path: Path,
        run_id: int | None,
        sources: Sequence[str],
        *,
        interval: float = WRITE_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._db_path = db_path
        self._run_id = run_id
        self._interval = interval
        self._clock = clock
        self._rows = {name: SourceProgress(name, i) for i, name in enumerate(sources)}
        self._written: dict[str, float] = {}
        if run_id is not None:
            self._guard(lambda: queue(db_path, run_id, list(self._rows)))

    def row(self, source: str) -> SourceProgress:
        return self._rows[source]

    def start(self, source: str) -> None:
        self._set(source, force=True, state="running")

    def step(self, source: str, done: int, total: int | None, label: str = "") -> None:
        """A source's own report: `done` of `total` steps finished, `label` is the current one."""
        self._set(source, done=done, total=total, label=label)

    def saved(self, source: str) -> None:
        """One more job from `source` was saved."""
        self._set(source, jobs=self._rows[source].jobs + 1)

    def finish(self, source: str, state: str, label: str = "") -> None:
        """End a source: done (its bar fills), skipped, failed or stopped, with why."""
        row = self._rows[source]
        done = row.total if state == "done" and row.total is not None else row.done
        self._set(source, force=True, state=state, done=done, label=label)

    def stop(self) -> None:
        """The run was stopped: every source not finished yet is stopped."""
        for name, row in self._rows.items():
            if row.state not in FINAL:
                self.finish(name, "stopped", row.label if row.state == "running" else "")

    def _set(self, source: str, *, force: bool = False, **changes: object) -> None:
        row = replace(self._rows[source], **changes)  # type: ignore[arg-type]
        self._rows[source] = row
        if self._run_id is None:
            return
        now = self._clock()
        if not force and now - self._written.get(source, float("-inf")) < self._interval:
            return
        self._written[source] = now
        run_id = self._run_id
        self._guard(lambda: save(self._db_path, run_id, row))

    @staticmethod
    def _guard(write: Callable[[], None]) -> None:
        try:
            write()
        except Exception as e:  # noqa: BLE001 - progress must never break a fetch
            logger.warning("fetch: could not save search progress: %s", e)
