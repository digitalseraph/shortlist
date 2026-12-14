"""Saved history of fetch / rank / tailor runs, one per profile database.

`recorded_run` wraps a run: it stores each progress line, captures WARNING+
records from the `shortlist` loggers raised on the same thread (scraper
failures like a LinkedIn 429 are only logged, never returned), and records
the outcome. Only the last `KEEP_RUNS` runs are kept.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shortlist.store.db import connect, migrate

KEEP_RUNS = 100

# A run still marked "running" with no new line for this long died with its
# process (crash, restart), so it no longer blocks a new run of its kind.
ACTIVE_WINDOW = timedelta(minutes=30)


@dataclass(frozen=True)
class Run:
    id: int
    kind: str
    started_at: str
    finished_at: str | None
    status: str
    summary: str | None


@dataclass(frozen=True)
class Line:
    at: str
    level: str
    message: str


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def start(db_path: Path, kind: str) -> int:
    # Profiles created before run history are still at schema 3; migrations
    # only ran on `db init` / profile create, so bring them up to date here.
    migrate(db_path)
    with connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO task_runs (kind, started_at, status) VALUES (?, ?, 'running')",
            (kind, _now()),
        )
        return int(cur.lastrowid or 0)


def log(db_path: Path, run_id: int, message: str, level: str = "info") -> None:
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO task_log (run_id, at, level, message) VALUES (?, ?, ?, ?)",
            (run_id, _now(), level, message),
        )


def finish(db_path: Path, run_id: int, status: str, summary: str | None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE task_runs SET status = ?, summary = ?, finished_at = ? WHERE id = ?",
            (status, summary, _now(), run_id),
        )


def list_runs(db_path: Path, limit: int = KEEP_RUNS) -> list[Run]:
    migrate(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, kind, started_at, finished_at, status, summary "
            "FROM task_runs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [Run(*row) for row in rows]


def active(db_path: Path, kind: str) -> Run | None:
    """The newest `kind` run that is still going, or None.

    Any process (web, TUI, CLI) can be running it; the database is the one
    place they all write to.
    """
    migrate(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, kind, started_at, finished_at, status, summary, "
            "       COALESCE((SELECT MAX(at) FROM task_log WHERE run_id = r.id), started_at) "
            "FROM task_runs r WHERE kind = ? AND status = 'running' "
            "ORDER BY id DESC LIMIT 1",
            (kind,),
        ).fetchone()
    if row is None:
        return None
    last_seen = datetime.fromisoformat(row[6])
    if datetime.now(UTC) - last_seen > ACTIVE_WINDOW:
        return None
    return Run(*row[:6])


def lines(db_path: Path, run_id: int) -> list[Line]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT at, level, message FROM task_log WHERE run_id = ? ORDER BY id",
            (run_id,),
        ).fetchall()
    return [Line(*row) for row in rows]


def _close_stale_and_prune(db_path: Path, kind: str, current: int) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE task_runs SET status = 'interrupted' "
            "WHERE kind = ? AND status = 'running' AND id != ?",
            (kind, current),
        )
        conn.execute(
            "DELETE FROM task_runs WHERE id NOT IN "
            "(SELECT id FROM task_runs ORDER BY id DESC LIMIT ?)",
            (KEEP_RUNS,),
        )


class _ThreadWarnings(logging.Handler):
    """Store one thread's WARNING+ records, and INFO records marked as progress
    (`logger.info(..., extra={"progress": True})`), into one run."""

    def __init__(self, db_path: Path, run_id: int) -> None:
        super().__init__(level=logging.INFO)
        self._db_path = db_path
        self._run_id = run_id
        self._thread = threading.get_ident()

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread != self._thread:
            return
        if record.levelno < logging.WARNING and not getattr(record, "progress", False):
            return
        try:
            log(self._db_path, self._run_id, record.getMessage(), record.levelname.lower())
        except Exception:  # noqa: BLE001 - logging must never break the run
            self.handleError(record)


class Recorder:
    """Callable progress sink for one run; set `summary` before the run ends."""

    def __init__(self, db_path: Path, run_id: int) -> None:
        self.db_path = db_path
        self.run_id = run_id
        self.summary: str | None = None

    def __call__(self, message: str) -> None:
        log(self.db_path, self.run_id, message)


@contextmanager
def recorded_run(db_path: Path, kind: str) -> Generator[Recorder]:
    run_id = start(db_path, kind)
    _close_stale_and_prune(db_path, kind, run_id)
    recorder = Recorder(db_path, run_id)
    handler = _ThreadWarnings(db_path, run_id)
    shortlist_logger = logging.getLogger("shortlist")
    if shortlist_logger.getEffectiveLevel() > logging.INFO:
        # Let progress INFO records reach the handler; nothing prints them.
        shortlist_logger.setLevel(logging.INFO)
    shortlist_logger.addHandler(handler)
    try:
        yield recorder
    except BaseException as exc:
        finish(db_path, run_id, "error", str(exc) or type(exc).__name__)
        raise
    else:
        finish(db_path, run_id, "ok", recorder.summary)
    finally:
        shortlist_logger.removeHandler(handler)
