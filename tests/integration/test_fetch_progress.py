"""Per-source progress of a job search: the store, the fetch loops (web/TUI
worker and CLI) that keep it, and the steps each kind of source reports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from typer.testing import CliRunner

from shortlist import profiles
from shortlist.config import Prefs
from shortlist.models import RawJob
from shortlist.sources.ats.greenhouse import GreenhouseSource
from shortlist.sources.ats.icims import IcimsSource
from shortlist.sources.ats.workday import WorkdaySource
from shortlist.sources.base import Source
from shortlist.sources.curated.jooble import JoobleSource
from shortlist.sources.curated.remotive import RemotiveSource
from shortlist.sources.scraped.indeed import IndeedBanDetectedError
from shortlist.store import db as store_db
from shortlist.store import pauses, progress, runs
from shortlist.store.db import migrate
from shortlist.store.progress import FetchProgress, SourceProgress
from shortlist_tui import workers
from tests.fake_sources import waits_for_stop

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _raw(source: str, n: int) -> RawJob:
    return RawJob(
        source=source,
        external_id=f"{source}:{n}",
        company="Acme",
        title=f"Analyst {n}",
        url=f"https://example.com/{source}/{n}",
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


def _source(name: str, jobs: int = 0, *, steps: int = 0, error: Exception | None = None) -> Source:
    """A fake source: reports `steps` steps, yields `jobs` jobs, then raises `error`."""

    class Fake(Source):
        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            for i in range(steps):
                self._step(i, steps, f"step {i + 1}")
            for i in range(jobs):
                yield _raw(name, i)
            if steps:
                self._step(steps, steps, "")
            if error:
                raise error

    Fake.name = name
    return Fake()


def _prefs() -> Prefs:
    return Prefs.model_validate(
        {
            "titles": ["Analyst"],
            "locations": ["Remote"],
            "remote_ok": True,
            "comp_floor_usd": 0,
            "exclude_keywords": [],
            "seniority": [],
        }
    )


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "db.sqlite"
    migrate(path)
    return path


def _rows(db: Path) -> dict[str, SourceProgress]:
    [run] = runs.list_runs(db, limit=1)
    return {row.source: row for row in progress.for_run(db, run.id)}


# --- store --------------------------------------------------------------------


def test_queue_save_and_read_back_in_order(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    progress.queue(db, run_id, ["workday", "greenhouse"])

    progress.save(db, run_id, SourceProgress("greenhouse", 1, "running", 2, 5, "Stripe", 7))

    first, second = progress.for_run(db, run_id)
    assert (first.source, first.state, first.done, first.total) == ("workday", "queued", 0, None)
    assert (second.source, second.state, second.done, second.total) == (
        "greenhouse",
        "running",
        2,
        5,
    )
    assert (second.label, second.jobs) == ("Stripe", 7)
    assert second.updated_at


def test_save_refuses_an_unknown_state(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    progress.queue(db, run_id, ["rss"])
    with pytest.raises(ValueError, match="unknown progress state"):
        progress.save(db, run_id, SourceProgress("rss", 0, "sleeping"))


def test_progress_goes_with_its_run(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    progress.queue(db, run_id, ["rss"])
    with store_db.connect(db) as conn:
        conn.execute("DELETE FROM task_runs WHERE id = ?", (run_id,))
    assert progress.for_run(db, run_id) == []


def test_tracker_throttles_steps_but_always_writes_start_and_finish(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    now = [100.0]
    tracker = FetchProgress(db, run_id, ["workday"], interval=0.5, clock=lambda: now[0])

    tracker.start("workday")
    tracker.step("workday", 1, 84, "Wellstar, search 2 of 7")  # within 0.5 s: not written
    [row] = progress.for_run(db, run_id)
    assert (row.state, row.done, row.total) == ("running", 0, None)

    now[0] += 0.6
    tracker.saved("workday")
    [row] = progress.for_run(db, run_id)
    assert (row.done, row.total, row.label, row.jobs) == (1, 84, "Wellstar, search 2 of 7", 1)

    tracker.saved("workday")  # throttled again, but finishing writes everything
    tracker.finish("workday", "done")
    [row] = progress.for_run(db, run_id)
    assert (row.state, row.done, row.total, row.jobs) == ("done", 84, 84, 2)


def test_tracker_without_a_run_writes_nothing(db: Path) -> None:
    tracker = FetchProgress(db, None, ["rss"])
    tracker.start("rss")
    tracker.finish("rss", "done")
    assert tracker.row("rss").state == "done"
    with store_db.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM task_progress").fetchone() == (0,)


def test_tracker_stop_marks_unfinished_sources_stopped(db: Path) -> None:
    run_id = runs.start(db, "fetch")
    tracker = FetchProgress(db, run_id, ["a", "b", "c"])
    tracker.finish("a", "done")
    tracker.start("b")
    tracker.stop()
    assert [r.state for r in progress.for_run(db, run_id)] == ["done", "stopped", "stopped"]


def test_a_failing_progress_write_is_logged_not_raised(
    db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_a: object, **_kw: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(progress, "save", broken)
    monkeypatch.setattr(progress, "queue", broken)
    tracker = FetchProgress(db, runs.start(db, "fetch"), ["rss"])
    tracker.start("rss")
    tracker.finish("rss", "done")
    assert "could not save search progress: database is locked" in caplog.text


# --- fetch loops ----------------------------------------------------------------


def _use(monkeypatch: pytest.MonkeyPatch, sources: list[Source]) -> None:
    monkeypatch.setattr("shortlist_tui.workers._build_sources", lambda _prefs: sources)
    monkeypatch.setattr("shortlist.cli._build_sources", lambda _prefs: sources)


def test_worker_records_every_source_state(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store_db.mark_source_cooldown(db, "cooled", until=datetime.now(UTC) + timedelta(hours=1))
    pauses.pause(db, "paused", "", until=datetime.now(UTC) + timedelta(hours=2))
    _use(
        monkeypatch,
        [
            _source("good", 3, steps=4),
            _source("cooled"),
            _source("paused"),
            _source("broken", 1, error=RuntimeError("HTTP 503 from the API\nmore detail")),
            _source("banned", error=IndeedBanDetectedError("captcha")),
        ],
    )

    workers.fetch_all(db, _prefs())

    rows = _rows(db)
    assert [r.source for r in sorted(rows.values(), key=lambda r: r.position)] == [
        "good",
        "cooled",
        "paused",
        "broken",
        "banned",
    ]
    good = rows["good"]
    assert (good.state, good.done, good.total, good.jobs) == ("done", 4, 4, 3)
    assert rows["cooled"].state == "skipped"
    assert rows["cooled"].label == progress.COOLED
    assert rows["paused"].state == "skipped"
    assert rows["paused"].label.startswith("Skipped: paused until ")
    assert (rows["broken"].state, rows["broken"].label) == ("failed", "HTTP 503 from the API")
    assert rows["broken"].jobs == 1
    assert (rows["banned"].state, rows["banned"].label) == ("failed", progress.BLOCKED)


def test_worker_marks_sources_stopped_when_the_run_is_stopped(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop_now() -> None:
        run = runs.active(db, "fetch")
        assert run is not None
        runs.request_cancel(db, run.id)

    class Stopper(Source):
        name = "first"

        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            self._step(1, 3, "Wellstar, search 2 of 3")
            yield _raw("first", 0)
            stop_now()

    _use(monkeypatch, [Stopper(), waits_for_stop("second", _raw)])

    with pytest.raises(runs.RunCancelled):
        workers.fetch_all(db, _prefs())

    rows = _rows(db)
    assert rows["first"].state == "done"  # Stop came as it ended
    assert rows["second"].state == "stopped"
    assert rows["second"].jobs == 0


def test_progress_write_failure_does_not_break_the_fetch(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: object, **_kw: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(progress, "save", broken)
    monkeypatch.setattr(progress, "queue", broken)
    _use(monkeypatch, [_source("good", 2, steps=2)])

    summary = workers.fetch_all(db, _prefs())

    assert summary == "fetched 2 jobs"
    assert len(store_db.list_jobs(db)) == 2
    [run] = runs.list_runs(db, limit=1)
    assert run.status == "ok"


def test_cli_fetch_records_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from shortlist.cli import app

    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("sam", "Sam")
    runner = CliRunner()
    runner.invoke(app, ["config", "init"])
    _use(monkeypatch, [_source("good", 2, steps=3), _source("broken", error=RuntimeError("nope"))])

    result = runner.invoke(app, ["fetch", "--no-rank"])

    assert result.exit_code == 0, result.output
    rows = _rows(prof.db_path)
    assert (rows["good"].state, rows["good"].done, rows["good"].total) == ("done", 3, 3)
    assert rows["good"].jobs == 2
    assert (rows["broken"].state, rows["broken"].label) == ("failed", "nope")


# --- steps each source reports -----------------------------------------------------


def _recorder(src: Source) -> list[tuple[int, int | None, str]]:
    seen: list[tuple[int, int | None, str]] = []
    src.set_progress(lambda done, total, label: seen.append((done, total, label)))
    return seen


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


WD = "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers"
WD_API = "https://wellstar.wd1.myworkdayjobs.com/wday/cxs/wellstar/wellstarcareers"
WD_PAUSED = "https://grady.wd1.myworkdayjobs.com/en-US/gradycareers"


@respx.mock
def test_workday_counts_one_step_per_search_on_every_site() -> None:
    respx.post(f"{WD_API}/jobs").mock(
        return_value=httpx.Response(200, json={"total": 0, "jobPostings": []})
    )
    src = WorkdaySource(
        ["Wellstar | " + WD, "Grady | " + WD_PAUSED], ["PACS", "Epic", "Cerner"], delay_s=0
    )
    src.skip_targets({"grady.wd1.myworkdayjobs.com/gradycareers": datetime.now(UTC)})
    seen = _recorder(src)

    list(src.fetch(since=None))

    assert {total for _, total, _ in seen} == {6}
    assert seen[:3] == [
        (0, 6, "Wellstar, search 1 of 3"),
        (1, 6, "Wellstar, search 2 of 3"),
        (2, 6, "Wellstar, search 3 of 3"),
    ]
    # The paused site still counts its searches, so the bar completes.
    assert seen[-1] == (6, 6, "Grady, paused")


@respx.mock
def test_icims_counts_one_step_per_search_on_every_portal() -> None:
    ns = "https://careers-northside.icims.com"
    respx.get(f"{ns}/jobs/search").mock(
        return_value=httpx.Response(200, text="<html><body>No jobs</body></html>")
    )
    src = IcimsSource(
        ["Northside | careers-northside.icims.com", "Emory | clinical-emory.icims.com"],
        ["PACS", "CT"],
        delay_s=0,
    )
    src.skip_targets({"clinical-emory.icims.com": datetime.now(UTC)})
    seen = _recorder(src)

    list(src.fetch(since=None))

    assert seen[0] == (0, 4, "Northside, search 1 of 2")
    assert seen[1] == (1, 4, "Northside, search 2 of 2")
    assert seen[-1] == (4, 4, "Emory, paused")


@respx.mock
def test_greenhouse_counts_companies() -> None:
    payload = _load("greenhouse_acme_page1.json")
    respx.get(url__regex=r"https://boards-api\.greenhouse\.io/v1/boards/\w+/jobs").mock(
        return_value=httpx.Response(200, json=payload)
    )
    src = GreenhouseSource(companies={"acme": "Acme", "globex": "Globex"})
    seen = _recorder(src)

    list(src.fetch(since=None))

    assert seen == [(0, 2, "Acme"), (1, 2, "Globex"), (2, 2, "")]


@respx.mock
def test_jooble_counts_queries_times_locations() -> None:
    respx.post(url__regex=r"https://jooble\.org/api/.*").mock(
        return_value=httpx.Response(200, json={"jobs": []})
    )
    src = JoobleSource(
        queries=["Analyst", "PACS"], locations=["Atlanta, GA", "Remote"], api_key="k"
    )
    seen = _recorder(src)

    list(src.fetch(since=None))

    assert [label for _, _, label in seen] == [
        '"Analyst" in Atlanta, GA',
        '"Analyst", remote',
        '"PACS" in Atlanta, GA',
        '"PACS", remote',
        "",
    ]
    assert {total for _, total, _ in seen} == {4}
    assert seen[-1][0] == 4


@respx.mock
def test_single_request_sources_count_one_step() -> None:
    respx.get(url__regex=r"https://remotive\.com/.*").mock(
        return_value=httpx.Response(200, json={"jobs": []})
    )
    src = RemotiveSource()
    seen = _recorder(src)

    list(src.fetch(since=None))

    assert seen == [(0, 1, ""), (1, 1, "")]
