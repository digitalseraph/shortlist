"""The shared job search engine runs sources at once: browser scrapers share one
lane, only the calling thread writes to the database, and Stop, bans, pauses
and the run log keep working."""

from __future__ import annotations

import contextvars
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import pytest

from shortlist import fetching
from shortlist.config import Prefs
from shortlist.models import RawJob
from shortlist.sources._ratelimit import RateLimitHit
from shortlist.sources.base import Source
from shortlist.sources.scraped.indeed import IndeedBanDetectedError
from shortlist.store import db as store_db
from shortlist.store import pauses, progress, runs
from shortlist.store.db import migrate
from shortlist_tui import workers
from tests.fake_sources import WAIT, waits_for_stop

logger = logging.getLogger("shortlist.sources.fake")


def _raw(source: str, n: int) -> RawJob:
    return RawJob(
        source=source,
        external_id=f"{source}:{n}",
        company="Acme",
        title=f"Analyst {n}",
        url=f"https://example.com/{source}/{n}",
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


def _source(
    name: str,
    jobs: int = 0,
    *,
    before: Callable[[], None] = lambda: None,
    error: Exception | None = None,
    browser: bool = False,
) -> Source:
    """A fake source: runs `before`, yields `jobs` jobs, then raises `error`."""

    class Fake(Source):
        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            before()
            for i in range(jobs):
                yield _raw(name, i)
            if error:
                raise error

    Fake.name = name
    Fake.browser = browser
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


def _run(db: Path, sources: list[Source]) -> tuple[str, list[str]]:
    lines: list[str] = []
    with runs.recorded_run(db, "fetch") as rec:
        rec.summary = fetching.fetch_sources(
            db,
            sources,
            lambda message, _level: lines.append(message),
            check_cancel=rec.check_cancel,
            run_id=rec.run_id,
        )
    return rec.summary, lines


def _rows(db: Path) -> dict[str, progress.SourceProgress]:
    [run] = runs.list_runs(db, limit=1)
    return {row.source: row for row in progress.for_run(db, run.id)}


def _stop_current(db: Path) -> None:
    run = runs.active(db, "fetch")
    assert run is not None
    assert runs.request_cancel(db, run.id)


def test_sources_run_at_the_same_time(db: Path) -> None:
    """Each source waits for the other to start: one after another, both time out."""
    a_started, b_started = threading.Event(), threading.Event()

    def meet(mine: threading.Event, other: threading.Event) -> Callable[[], None]:
        def wait() -> None:
            mine.set()
            if not other.wait(WAIT):
                raise RuntimeError("ran alone")

        return wait

    summary, _ = _run(
        db,
        [
            _source("a", 1, before=meet(a_started, b_started)),
            _source("b", 2, before=meet(b_started, a_started)),
        ],
    )

    assert summary == "fetched 3 jobs"
    assert {r.state for r in _rows(db).values()} == {"done"}


def test_browser_sources_share_one_lane(db: Path) -> None:
    running = 0
    most = 0
    lock = threading.Lock()
    overlapped = threading.Event()

    def browse() -> None:
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
            if running > 1:
                overlapped.set()
        # Give a second browser source every chance to start alongside this one.
        overlapped.wait(0.2)
        with lock:
            running -= 1

    scrapers = [
        _source(n, 1, before=browse, browser=True)
        for n in ("indeed", "linkedin", "welcometothejungle")
    ]
    summary, _ = _run(db, [*scrapers, _source("api", 1)])

    assert summary == "fetched 4 jobs"
    assert most == 1


def test_only_the_calling_thread_writes_jobs(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    writers: set[str] = set()
    real = store_db.upsert_job

    def spy(path: Path, raw: RawJob, **kw: object) -> object:
        writers.add(threading.current_thread().name)
        return real(path, raw, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(store_db, "upsert_job", spy)

    _run(db, [_source("a", 3), _source("b", 3), _source("c", 3, browser=True)])

    assert writers == {threading.current_thread().name}
    assert len(store_db.list_jobs(db)) == 9


def test_a_failing_job_write_is_logged_and_the_search_goes_on(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = store_db.upsert_job

    def flaky(path: Path, raw: RawJob, **kw: object) -> object:
        if raw.external_id == "a:1":
            raise RuntimeError("disk full")
        return real(path, raw, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(store_db, "upsert_job", flaky)

    summary, lines = _run(db, [_source("a", 3)])

    assert summary == "fetched 2 jobs"
    assert any("could not save a job" in ln and "disk full" in ln for ln in lines)


def test_one_failing_source_does_not_stop_the_others(db: Path) -> None:
    summary, lines = _run(
        db, [_source("broken", 1, error=RuntimeError("HTTP 503")), _source("good", 2)]
    )

    assert summary == "fetched 3 jobs (1 errors)"
    rows = _rows(db)
    assert (rows["broken"].state, rows["broken"].label) == ("failed", "HTTP 503")
    assert rows["good"].state == "done"
    assert "fetch[broken]: error: HTTP 503" in lines
    assert "fetch[good]: +2 jobs" in lines
    assert store_db.source_last_fetched(db, "good") is not None
    assert store_db.source_last_fetched(db, "broken") is None


def test_a_ban_cools_the_source_down(db: Path) -> None:
    summary, lines = _run(
        db, [_source("indeed", error=IndeedBanDetectedError("captcha"), browser=True)]
    )

    assert summary == "fetched 0 jobs (1 errors)"
    assert store_db.is_source_in_cooldown(db, "indeed")
    assert (_rows(db)["indeed"].state, _rows(db)["indeed"].label) == ("failed", progress.BLOCKED)
    assert "fetch[indeed]: banned, cooled 24h" in lines


def test_cooled_and_paused_sources_are_skipped(db: Path) -> None:
    store_db.mark_source_cooldown(db, "cooled", until=datetime.now(UTC) + timedelta(hours=1))
    pauses.pause(db, "paused", "", until=datetime.now(UTC) + timedelta(hours=2))

    summary, _ = _run(db, [_source("cooled", 1), _source("paused", 1), _source("good", 1)])

    assert summary == "fetched 1 jobs (2 cooled)"
    rows = _rows(db)
    assert (rows["cooled"].state, rows["paused"].state) == ("skipped", "skipped")


def test_pause_outcomes_are_recorded_per_source(db: Path) -> None:
    class Limited(Source):
        name: ClassVar[str] = "workday"

        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            yield _raw("workday", 0)

        def target_outcomes(self) -> dict[str, RateLimitHit | None]:
            return {"a/x": RateLimitHit("Philips")}

    _, lines = _run(db, [Limited(), _source("other", 1)])

    [p] = pauses.active_pauses(db, "workday").values()
    assert (p.target, p.label) == ("a/x", "Philips")
    assert any(ln.startswith("workday: Philips paused until ") for ln in lines)
    assert pauses.active_pauses(db, "other") == {}


def test_stop_keeps_saved_jobs_and_marks_what_did_not_finish(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runs, "CANCEL_CHECK_INTERVAL", 0.0)
    monkeypatch.setattr(fetching, "MAX_WORKERS", 2)
    sources = [
        _source("quick", 2),
        waits_for_stop("slow", _raw),
        _source("queued", 1),  # waits for a free worker; Stop comes first
    ]
    first = sources[0]
    original = first.fetch

    def fetch_then_stop(since: datetime | None) -> Iterator[RawJob]:
        yield from original(since)
        _stop_current(db)

    monkeypatch.setattr(first, "fetch", fetch_then_stop)

    with pytest.raises(runs.RunCancelled, match=r"Searched 1 of 3 sources\. 2 jobs saved\."):
        _run(db, sources)

    rows = _rows(db)
    assert rows["quick"].state == "done"
    assert rows["slow"].state == "stopped"
    assert rows["queued"].state == "stopped"
    assert sorted(j.source for j in store_db.list_jobs(db)) == ["quick", "quick"]
    assert store_db.source_last_fetched(db, "slow") is None
    [run] = runs.list_runs(db)
    assert run.status == "cancelled"


def test_warnings_from_source_threads_land_in_the_run_log(db: Path) -> None:
    outsider_done = threading.Event()

    def outsider() -> None:
        logger.warning("someone else's search")
        outsider_done.set()

    def warn() -> None:
        assert threading.current_thread() is not threading.main_thread()
        logger.warning("fake: load failed: 429")
        logger.info("fake: searching 1 of 2", extra={"progress": True})
        logger.info("fake: detail call")  # plain INFO: not kept
        # A thread outside this run, logging while the run is going.
        threading.Thread(target=outsider).start()
        assert outsider_done.wait(WAIT)

    _run(db, [_source("a", 1, before=warn), _source("b", 1)])

    [run] = runs.list_runs(db)
    messages = [line.message for line in runs.lines(db, run.id)]
    assert "fake: load failed: 429" in messages
    assert "fake: searching 1 of 2" in messages
    assert "fake: detail call" not in messages
    assert "someone else's search" not in messages


def test_another_runs_worker_threads_are_kept_apart(db: Path, tmp_path: Path) -> None:
    """Two people's searches at once: each run keeps only its own sources' lines."""
    other_db = tmp_path / "other.sqlite"
    migrate(other_db)
    mine_logged, theirs_logged = threading.Event(), threading.Event()

    def log_then_wait(message: str, mine: threading.Event, other: threading.Event) -> None:
        logger.warning(message)
        mine.set()
        assert other.wait(WAIT)

    theirs = threading.Thread(
        target=contextvars.Context().run,
        args=(
            _run,
            other_db,
            [_source("t", 1, before=lambda: log_then_wait("theirs", theirs_logged, mine_logged))],
        ),
    )
    theirs.start()
    _run(db, [_source("m", 1, before=lambda: log_then_wait("mine", mine_logged, theirs_logged))])
    theirs.join(WAIT)

    [mine] = runs.list_runs(db)
    [other] = runs.list_runs(other_db)
    assert [ln.message for ln in runs.lines(db, mine.id) if ln.level == "warning"] == ["mine"]
    assert [ln.message for ln in runs.lines(other_db, other.id) if ln.level == "warning"] == [
        "theirs"
    ]


def test_cli_and_worker_both_use_the_engine(
    tmp_path: Path, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from shortlist import profiles
    from shortlist.cli import app

    calls: list[str] = []

    def fake(db_path: Path, sources: list[Source], report: fetching.Report, **_kw: object) -> str:
        calls.append(str(db_path))
        report("fetch: 0 sources configured", "info")
        return "fetched 0 jobs"

    monkeypatch.setattr("shortlist.cli.fetch_sources", fake)
    monkeypatch.setattr("shortlist_tui.workers.fetch_sources", fake)
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("sam", "Sam")
    CliRunner().invoke(app, ["config", "init"])

    result = CliRunner().invoke(app, ["fetch", "--no-rank"])
    workers.fetch_all(db, _prefs())

    assert result.exit_code == 0, result.output
    assert calls == [str(prof.db_path), str(db)]


def test_saved_jobs_get_pay_from_their_description(db: Path) -> None:
    """Boards like Ashby print the salary only in the description."""

    class Posting(Source):
        name = "posting"

        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            yield _raw("posting", 1).model_copy(
                update={"description_md": "<p>Salary range: $150,000&ndash;$180,000</p>"}
            )

    _run(db, [Posting()])

    [job] = store_db.list_jobs(db)
    assert (job.comp_min, job.comp_max) == (150000, 180000)
