"""Saved history of fetch / rank / tailor runs, one per profile database.

`recorded_run` wraps a run: it stores each progress line, captures WARNING+
records from the `shortlist` loggers raised by the run's own work (scraper
failures like a LinkedIn 429 are only logged, never returned), and records
the outcome. Only the last `KEEP_RUNS` runs are kept.

"The run's own work" is the code running in the run's context: the thread
that opened `recorded_run`, plus any worker thread started with a copy of
that context (`contextvars.copy_context().run`), as a job search does for
its sources. Another person's run in the same server has its own context,
so its records never land in this run.

Stopping a run is cooperative: threads can't be killed safely, so
`request_cancel` sets a flag in the database (any process can) and the run
calls `Recorder.check_cancel` between steps. A step already under way, such
as an API call or a source's rate-limit wait, finishes before the stop takes
effect. Work saved before the stop stays saved.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from shortlist.store.db import connect, migrate

KEEP_RUNS = 100

# A run still marked "running" with no new line for this long died with its
# process (crash, restart), so it no longer blocks a new run of its kind.
ACTIVE_WINDOW = timedelta(minutes=30)

# How often `Recorder.check_cancel` may read the database, in seconds.
CANCEL_CHECK_INTERVAL = 1.0

_COLUMNS = "id, kind, started_at, finished_at, status, summary, cancel_requested"

# The run whose log the current code writes to; see the module docstring.
# The Recorder itself, not the run id: two profiles' databases share run ids.
_CURRENT_RUN: ContextVar[Recorder | None] = ContextVar("shortlist_current_run", default=None)


class RunCancelled(Exception):  # noqa: N818 - reads as the outcome, like KeyboardInterrupt
    """Someone asked the run to stop. The message is the run's summary."""


class CancelCheck(Protocol):
    """`Recorder.check_cancel`, as passed down to the work it records."""

    def __call__(self, summary: str = "", *, force: bool = False) -> None: ...


def never_cancelled(summary: str = "", *, force: bool = False) -> None:
    """The `CancelCheck` for work run outside a recorded run."""


@dataclass(frozen=True)
class Run:
    id: int
    kind: str
    started_at: str
    finished_at: str | None
    status: str
    summary: str | None
    cancel_requested: bool = False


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
            "INSERT INTO task_runs (kind, started_at, status, pid) VALUES (?, ?, 'running', ?)",
            (kind, _now(), os.getpid()),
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


def _run(row: tuple[Any, ...]) -> Run:
    """A `_COLUMNS` row as a Run (SQLite stores the flag as 0/1)."""
    return Run(row[0], row[1], row[2], row[3], row[4], row[5], bool(row[6]))


def list_runs(db_path: Path, limit: int = KEEP_RUNS) -> list[Run]:
    migrate(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM task_runs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_run(row) for row in rows]


def get(db_path: Path, run_id: int) -> Run | None:
    migrate(db_path)
    with connect(db_path) as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM task_runs WHERE id = ?", (run_id,)).fetchone()
    return _run(row) if row else None


def _process_alive(pid: int | None) -> bool:
    """Is the process that started a run still there? Unknown (None) counts as gone:
    such rows predate pids, and every process that wrote them has since restarted."""
    if pid is None:
        return False
    try:
        os.kill(pid, 0)  # signal 0: existence check only
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive, owned by someone else
    return True


def _owner_pid(db_path: Path, run_id: int) -> int | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT pid FROM task_runs WHERE id = ?", (run_id,)).fetchone()
    return row[0] if row else None


def request_cancel(db_path: Path, run_id: int) -> bool:
    """Ask a run to stop at its next check point. False if it is not running.

    A run whose process has gone (e.g. the server restarted) can't reach a
    check point, so it is closed at once.
    """
    migrate(db_path)
    with connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE task_runs SET cancel_requested = 1 WHERE id = ? AND status = 'running'",
            (run_id,),
        )
        if cur.rowcount != 1:
            return False
    if not _process_alive(_owner_pid(db_path, run_id)):
        finish(
            db_path, run_id, "cancelled", "Stopped. It had already ended when Shortlist restarted."
        )
    return True


def cancel_requested(db_path: Path, run_id: int) -> bool:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT cancel_requested FROM task_runs WHERE id = ? AND status = 'running'",
            (run_id,),
        ).fetchone()
    return bool(row and row[0])


def active(db_path: Path, kind: str) -> Run | None:
    """The newest `kind` run that is still going, or None.

    Any process (web, TUI, CLI) can be running it; the database is the one
    place they all write to.
    """
    migrate(db_path)
    with connect(db_path) as conn:
        row = conn.execute(
            f"SELECT {_COLUMNS}, "
            "       COALESCE((SELECT MAX(at) FROM task_log WHERE run_id = r.id), started_at) "
            "FROM task_runs r WHERE kind = ? AND status = 'running' "
            "ORDER BY id DESC LIMIT 1",
            (kind,),
        ).fetchone()
    if row is None:
        return None
    run = _run(row)
    if not _process_alive(_owner_pid(db_path, run.id)):
        # Its process is gone (server restart, crash): it will never finish itself.
        finish(db_path, run.id, "interrupted", run.summary)
        return None
    last_seen = datetime.fromisoformat(row[7])
    if datetime.now(UTC) - last_seen > ACTIVE_WINDOW:
        return None
    return _run(row)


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


class _RunWarnings(logging.Handler):
    """Store one run's WARNING+ records, and INFO records marked as progress
    (`logger.info(..., extra={"progress": True})`), into that run.

    Records come from the run's own threads (see the module docstring).
    It shares the run's `Recorder.log_lock`, so the run's log lines are
    written one at a time whichever thread they come from.
    """

    def __init__(self, recorder: Recorder) -> None:
        super().__init__(level=logging.INFO)
        self._recorder = recorder

    def emit(self, record: logging.LogRecord) -> None:
        rec = self._recorder
        if _CURRENT_RUN.get() is not rec:
            return
        if record.levelno < logging.WARNING and not getattr(record, "progress", False):
            return
        try:
            with rec.log_lock:
                log(rec.db_path, rec.run_id, record.getMessage(), record.levelname.lower())
        except Exception:  # noqa: BLE001 - logging must never break the run
            self.handleError(record)


class Recorder:
    """Callable progress sink for one run; set `summary` before the run ends."""

    def __init__(self, db_path: Path, run_id: int) -> None:
        self.db_path = db_path
        self.run_id = run_id
        self.summary: str | None = None
        self._next_check = 0.0
        self.log_lock = threading.Lock()

    def __call__(self, message: str) -> None:
        with self.log_lock:
            log(self.db_path, self.run_id, message)

    def check_cancel(self, summary: str = "", *, force: bool = False) -> None:
        """Raise `RunCancelled(summary)` if someone asked this run to stop.

        Cheap to call in a tight loop: unless `force`d, it reads the database
        at most once every `CANCEL_CHECK_INTERVAL` seconds.
        """
        now = time.monotonic()
        if not force and now < self._next_check:
            return
        self._next_check = now + CANCEL_CHECK_INTERVAL
        if cancel_requested(self.db_path, self.run_id):
            raise RunCancelled(summary)


@contextmanager
def recorded_run(db_path: Path, kind: str) -> Generator[Recorder]:
    run_id = start(db_path, kind)
    _close_stale_and_prune(db_path, kind, run_id)
    recorder = Recorder(db_path, run_id)
    handler = _RunWarnings(recorder)
    token = _CURRENT_RUN.set(recorder)
    shortlist_logger = logging.getLogger("shortlist")
    if shortlist_logger.getEffectiveLevel() > logging.INFO:
        # Let progress INFO records reach the handler; nothing prints them.
        shortlist_logger.setLevel(logging.INFO)
    shortlist_logger.addHandler(handler)
    try:
        yield recorder
    except RunCancelled as exc:
        finish(db_path, run_id, "cancelled", str(exc) or recorder.summary)
        raise
    except KeyboardInterrupt:
        finish(db_path, run_id, "cancelled", recorder.summary or "Stopped with Ctrl+C.")
        raise
    except BaseException as exc:
        finish(db_path, run_id, "error", str(exc) or type(exc).__name__)
        raise
    else:
        finish(db_path, run_id, "ok", recorder.summary)
    finally:
        shortlist_logger.removeHandler(handler)
        _CURRENT_RUN.reset(token)
