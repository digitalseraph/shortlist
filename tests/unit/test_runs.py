"""Saved history of fetch/rank/tailor runs: lines, outcome, captured warnings."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from shortlist.store import db as store_db
from shortlist.store import runs


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "db.sqlite"
    store_db.migrate(path)
    return path


def test_successful_run_keeps_lines_and_summary(db: Path) -> None:
    with runs.recorded_run(db, "fetch") as rec:
        rec("fetch[indeed]: starting…")
        rec("fetch[indeed]: +3 jobs")
        rec.summary = "fetched 3 jobs"

    [run] = runs.list_runs(db)
    assert (run.kind, run.status, run.summary) == ("fetch", "ok", "fetched 3 jobs")
    assert run.finished_at is not None
    assert [line.message for line in runs.lines(db, run.id)] == [
        "fetch[indeed]: starting…",
        "fetch[indeed]: +3 jobs",
    ]


def test_failed_run_is_marked_error_and_reraises(db: Path) -> None:
    with pytest.raises(RuntimeError, match="boom"), runs.recorded_run(db, "rank"):
        raise RuntimeError("boom")

    [run] = runs.list_runs(db)
    assert (run.status, run.summary) == ("error", "boom")


def test_warnings_from_this_thread_are_captured(db: Path) -> None:
    scraper_log = logging.getLogger("shortlist.sources.scraped.linkedin")
    with runs.recorded_run(db, "fetch"):
        scraper_log.warning("linkedin: load failed: 429")
        scraper_log.info("linkedin: fetching page")  # below WARNING: not kept

    [run] = runs.list_runs(db)
    [line] = runs.lines(db, run.id)
    assert (line.level, line.message) == ("warning", "linkedin: load failed: 429")


def test_progress_info_lines_are_captured(db: Path) -> None:
    """Sources mark INFO lines as progress so long searches show signs of life."""
    src_log = logging.getLogger("shortlist.sources.ats.workday")
    with runs.recorded_run(db, "fetch"):
        src_log.info("workday: searching Wellstar (1 of 2)", extra={"progress": True})
        src_log.info("workday: detail call")  # plain INFO: not kept

    [run] = runs.list_runs(db)
    [line] = runs.lines(db, run.id)
    assert (line.level, line.message) == ("info", "workday: searching Wellstar (1 of 2)")


def test_warnings_from_other_threads_are_not_captured(db: Path) -> None:
    """Two people's runs can overlap in the web server; each keeps only its own."""
    other = threading.Thread(
        target=lambda: logging.getLogger("shortlist.sources").warning("someone else")
    )
    with runs.recorded_run(db, "fetch"):
        other.start()
        other.join()

    [run] = runs.list_runs(db)
    assert runs.lines(db, run.id) == []


def test_runs_are_listed_newest_first(db: Path) -> None:
    for kind in ("fetch", "rank", "tailor"):
        with runs.recorded_run(db, kind):
            pass
    assert [run.kind for run in runs.list_runs(db)] == ["tailor", "rank", "fetch"]


def test_old_runs_are_pruned(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs, "KEEP_RUNS", 2)
    for i in range(4):
        with runs.recorded_run(db, "fetch") as rec:
            rec(f"run {i}")

    kept = runs.list_runs(db)
    assert len(kept) == 2
    assert [runs.lines(db, run.id)[0].message for run in kept] == ["run 3", "run 2"]


def test_database_from_before_run_history_is_upgraded(db: Path) -> None:
    """Existing profiles are at schema 3; recording or listing must not crash them."""
    with store_db.connect(db) as conn:
        conn.execute("DROP TABLE task_log")
        conn.execute("DROP TABLE task_runs")
        conn.execute("DELETE FROM _schema_version WHERE version >= 4")
    assert runs.list_runs(db) == []
    with runs.recorded_run(db, "fetch") as rec:
        rec("ok")
    assert len(runs.list_runs(db)) == 1


def test_unfinished_run_of_same_kind_is_marked_interrupted(db: Path) -> None:
    """A server stopped mid-fetch leaves a run 'running'; the next fetch closes it out."""
    stale = runs.start(db, "fetch")
    with runs.recorded_run(db, "fetch"):
        pass

    statuses = {run.id: run.status for run in runs.list_runs(db)}
    assert statuses[stale] == "interrupted"


def _backdate(db: Path, run_id: int, hours: int) -> None:
    old = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
    with store_db.connect(db) as conn:
        conn.execute("UPDATE task_runs SET started_at = ? WHERE id = ?", (old, run_id))
        conn.execute("UPDATE task_log SET at = ? WHERE run_id = ?", (old, run_id))


def test_active_finds_a_running_run_of_that_kind(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    found = runs.active(db, "fetch")
    assert found is not None and found.id == run_id
    assert runs.active(db, "rank") is None


def test_active_ignores_finished_runs(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    runs.finish(db, run_id, "ok", None)
    assert runs.active(db, "fetch") is None


def test_active_ignores_a_run_that_went_quiet_long_ago(db: Path) -> None:
    """A run left "running" by a crash or restart must not block forever."""
    run_id = runs.start(db, "fetch")
    _backdate(db, run_id, hours=3)
    assert runs.active(db, "fetch") is None


def test_active_counts_a_recent_log_line_as_a_sign_of_life(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    _backdate(db, run_id, hours=3)
    runs.log(db, run_id, "still going")
    assert runs.active(db, "fetch") is not None


# --- stopping a run -----------------------------------------------------------


def test_a_running_run_can_be_asked_to_stop(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    assert runs.cancel_requested(db, run_id) is False

    assert runs.request_cancel(db, run_id) is True
    assert runs.cancel_requested(db, run_id) is True
    assert runs.get(db, run_id) == runs.list_runs(db)[0]
    assert runs.list_runs(db)[0].cancel_requested is True


def test_a_finished_or_unknown_run_cannot_be_asked_to_stop(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    runs.finish(db, run_id, "ok", "fetched 0 jobs")

    assert runs.request_cancel(db, run_id) is False
    assert runs.cancel_requested(db, run_id) is False
    assert runs.request_cancel(db, 999) is False
    assert runs.get(db, 999) is None


def test_check_cancel_ends_the_run_as_cancelled_and_keeps_its_lines(db: Path) -> None:
    with pytest.raises(runs.RunCancelled), runs.recorded_run(db, "fetch") as rec:
        rec("fetch[hn]: +2 jobs")
        rec.check_cancel("not yet", force=True)  # nothing asked: carries on
        runs.request_cancel(db, rec.run_id)
        rec.check_cancel("Searched 1 of 3 sources. 2 jobs saved.", force=True)
        raise AssertionError("check_cancel should have stopped the run")

    [run] = runs.list_runs(db)
    assert (run.status, run.summary) == ("cancelled", "Searched 1 of 3 sources. 2 jobs saved.")
    assert run.finished_at is not None
    assert [line.message for line in runs.lines(db, run.id)] == ["fetch[hn]: +2 jobs"]


def test_check_cancel_reads_the_database_at_most_once_a_second(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [100.0]
    monkeypatch.setattr(runs.time, "monotonic", lambda: clock[0])
    reads: list[int] = []
    real = runs.cancel_requested
    monkeypatch.setattr(
        runs, "cancel_requested", lambda path, run_id: reads.append(run_id) or real(path, run_id)
    )
    with runs.recorded_run(db, "fetch") as rec:
        for _ in range(5):
            rec.check_cancel()
        clock[0] += 1.0
        rec.check_cancel()
        rec.check_cancel(force=True)

    assert len(reads) == 3  # first call, one after a second, one forced


def test_ctrl_c_ends_the_run_as_cancelled(db: Path) -> None:
    with pytest.raises(KeyboardInterrupt), runs.recorded_run(db, "rank") as rec:
        rec.summary = "embedded 10 jobs"
        raise KeyboardInterrupt

    [run] = runs.list_runs(db)
    assert (run.status, run.summary) == ("cancelled", "embedded 10 jobs")


def test_ctrl_c_without_a_summary_says_how_it_stopped(db: Path) -> None:
    with pytest.raises(KeyboardInterrupt), runs.recorded_run(db, "fetch"):
        raise KeyboardInterrupt

    [run] = runs.list_runs(db)
    assert (run.status, run.summary) == ("cancelled", "Stopped with Ctrl+C.")


def _dead_pid() -> int:
    """The pid of a process that has already exited."""
    import subprocess
    import sys

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _set_pid(db: Path, run_id: int, pid: int | None) -> None:
    with store_db.connect(db) as conn:
        conn.execute("UPDATE task_runs SET pid = ? WHERE id = ?", (pid, run_id))


def test_a_run_records_the_process_running_it(db: Path) -> None:
    import os

    run_id = runs.start(db, "fetch")
    with store_db.connect(db) as conn:
        (pid,) = conn.execute("SELECT pid FROM task_runs WHERE id = ?", (run_id,)).fetchone()
    assert pid == os.getpid()


def test_a_run_whose_process_died_is_not_active(db: Path) -> None:
    """A server restart kills the run's thread; it must not look like it's still going."""
    run_id = runs.start(db, "fetch")
    _set_pid(db, run_id, _dead_pid())

    assert runs.active(db, "fetch") is None
    run = runs.get(db, run_id)
    assert run is not None and run.status == "interrupted"


def test_stopping_a_run_whose_process_died_closes_it_now(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    _set_pid(db, run_id, _dead_pid())

    assert runs.request_cancel(db, run_id) is True
    run = runs.get(db, run_id)
    assert run is not None and run.status == "cancelled"


def test_stopping_a_run_from_before_pids_were_recorded_closes_it_now(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    _set_pid(db, run_id, None)

    assert runs.request_cancel(db, run_id) is True
    run = runs.get(db, run_id)
    assert run is not None and run.status == "cancelled"


def test_stopping_a_live_run_only_asks_it_to_stop(db: Path) -> None:
    run_id = runs.start(db, "fetch")  # owned by this (live) test process

    assert runs.request_cancel(db, run_id) is True
    run = runs.get(db, run_id)
    assert run is not None and run.status == "running" and run.cancel_requested
