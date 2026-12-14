"""Stopping a run: it ends at the next check point, keeps what it saved, and
a stopped job search is not followed by the automatic scoring."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import shortlist_tui.workers as workers
from shortlist import paths, profiles
from shortlist.cli import app as cli_app
from shortlist.config import DEFAULT_CONFIG_YAML, Config, load_config, load_prefs
from shortlist.models import RawJob
from shortlist.profiles import Profile
from shortlist.ranker.embeddings import EmbeddingService
from shortlist.sources.base import Source
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist_web.app import create_app
from tests.fake_sources import waits_for_stop

runner = CliRunner()


def _raw(source: str, n: int) -> RawJob:
    return RawJob(
        source=source,
        external_id=f"{source}:{n}",
        company="Acme",
        title=f"Senior Backend Engineer {n}",
        url=f"https://example.com/{source}/{n}",
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
        location="Remote",
        remote=True,
        description_md="Python work.",
    )


def _source(name: str, count: int, after: Callable[[], None] = lambda: None) -> Source:
    """A fake source yielding `count` jobs, then running `after` before it ends."""

    class Fake(Source):
        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            for i in range(count):
                yield _raw(name, i)
            after()

    Fake.name = name
    return Fake()


def _cfg() -> Config:
    return load_config(paths.config_path())


def _stop_current(db: Path) -> None:
    run = runs.active(db, "fetch")
    assert run is not None
    assert runs.request_cancel(db, run.id)


@pytest.fixture
def david(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(DEFAULT_CONFIG_YAML)
    prof = profiles.create("david", "David")
    prof.prefs_path.write_text(
        prof.prefs_path.read_text().replace("hn_enabled: false", "hn_enabled: true")
    )
    prof.resume_path.parent.mkdir(parents=True, exist_ok=True)
    prof.resume_path.write_text("# Resume\n")
    return prof


@pytest.fixture
def two_sources(david: Profile, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two sources at once; the person presses Stop while the first is finishing."""
    built = [
        _source("alpha", 2, after=lambda: _stop_current(david.db_path)),
        waits_for_stop("beta", _raw),
    ]
    monkeypatch.setattr(workers, "_build_sources", lambda _prefs: built)
    monkeypatch.setattr("shortlist.cli._build_sources", lambda _prefs: built)


@pytest.fixture
def rank_all(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock(return_value="cosine_scored=0")
    monkeypatch.setattr(workers, "rank_all", fake)
    return fake


# --- fetch --------------------------------------------------------------------


def test_fetch_stops_between_sources_and_keeps_saved_jobs(
    david: Profile, two_sources: None
) -> None:
    prefs = load_prefs(david.prefs_path)
    with pytest.raises(runs.RunCancelled):
        workers.fetch_all(david.db_path, prefs)

    [run] = runs.list_runs(david.db_path)
    assert (run.status, run.summary) == ("cancelled", "Searched 1 of 2 sources. 2 jobs saved.")
    assert sorted(j.source for j in store_db.list_jobs(david.db_path)) == ["alpha", "alpha"]
    assert store_db.source_last_fetched(david.db_path, "beta") is None


def test_fetch_stops_in_the_middle_of_a_source(
    david: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runs, "CANCEL_CHECK_INTERVAL", 0.0)
    many = _source("alpha", 10)
    original = many.fetch

    def fetch(since: datetime | None) -> Iterator[RawJob]:
        for i, job in enumerate(original(since)):
            if i == 3:
                _stop_current(david.db_path)
            yield job

    monkeypatch.setattr(many, "fetch", fetch)
    monkeypatch.setattr(workers, "_build_sources", lambda _prefs: [many])

    with pytest.raises(runs.RunCancelled, match="Searched 0 of 1 sources. 4 jobs saved."):
        workers.fetch_all(david.db_path, load_prefs(david.prefs_path))
    assert len(store_db.list_jobs(david.db_path)) == 4
    # Not marked fetched, so the next search starts this source over.
    assert store_db.source_last_fetched(david.db_path, "alpha") is None


def test_web_stopped_fetch_does_not_score(
    david: Profile, two_sources: None, rank_all: MagicMock
) -> None:
    client = TestClient(create_app())
    assert client.post("/p/david/fetch").status_code == 200

    rank_all.assert_not_called()
    assert [run.status for run in runs.list_runs(david.db_path)] == ["cancelled"]
    log = [msg for slug, _t, msg in client.app.state.task_log if slug == "david"]
    assert "fetch stopped: Searched 1 of 2 sources. 2 jobs saved." in log
    assert client.app.state.run_claims == set()


def test_cli_stopped_fetch_does_not_score(
    david: Profile, two_sources: None, rank_all: MagicMock
) -> None:
    result = runner.invoke(cli_app, ["fetch", "-p", "david"])

    assert result.exit_code == 1
    assert "Stopped. Searched 1 of 2 sources. 2 jobs saved." in result.output
    rank_all.assert_not_called()
    [run] = runs.list_runs(david.db_path)
    assert run.status == "cancelled"
    assert len(store_db.list_jobs(david.db_path)) == 2


@pytest.mark.asyncio
async def test_tui_stopped_fetch_does_not_score(
    david: Profile, two_sources: None, rank_all: MagicMock
) -> None:
    import shortlist_tui.app as app_mod

    async with app_mod.ShortlistApp(profile=david).run_test() as pilot:
        await pilot.pause()
        await pilot.press("f")
        await pilot.app.workers.wait_for_complete()
    rank_all.assert_not_called()
    assert runs.list_runs(david.db_path)[0].status == "cancelled"


# --- rank ---------------------------------------------------------------------


def test_rank_stops_between_embeddings(david: Profile, monkeypatch: pytest.MonkeyPatch) -> None:
    for i in range(5):
        store_db.upsert_job(david.db_path, _raw("alpha", i))
    monkeypatch.setattr(runs, "CANCEL_CHECK_INTERVAL", 0.0)
    encoded: list[str] = []

    def encode(text: str, **_kw: object) -> np.ndarray:
        encoded.append(text)
        if len(encoded) == 3:  # the resume, then two jobs
            run = runs.active(david.db_path, "rank")
            assert run is not None
            runs.request_cancel(david.db_path, run.id)
        v = np.random.default_rng(len(encoded)).standard_normal(384).astype("float32")
        return v / np.linalg.norm(v)

    model = MagicMock(encode=encode)
    monkeypatch.setattr(workers, "EmbeddingService", lambda **_kw: EmbeddingService(_model=model))

    with pytest.raises(runs.RunCancelled):
        workers.rank_all(
            david.db_path,
            cfg=_cfg(),
            prefs=load_prefs(david.prefs_path),
            resume_path=david.resume_path,
            anthropic_client=None,
        )

    [run] = runs.list_runs(david.db_path)
    assert (run.status, run.summary) == ("cancelled", "Embedded 2 of 5 new jobs.")
    assert len(encoded) == 3  # the other three jobs were never embedded
    jobs = store_db.list_jobs(david.db_path)
    assert sum(store_db.get_embedding(david.db_path, j.id) is not None for j in jobs) == 2


def test_rank_stops_before_the_ai_double_check(
    david: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_db.upsert_job(david.db_path, _raw("alpha", 0))
    model = MagicMock()
    model.encode = lambda _t, **_kw: np.ones(384, dtype="float32") / np.sqrt(384)
    monkeypatch.setattr(workers, "EmbeddingService", lambda **_kw: EmbeddingService(_model=model))
    client = MagicMock()

    def stop_at(message: str) -> None:
        if message.startswith("rank: scored"):
            run = runs.active(david.db_path, "rank")
            assert run is not None
            runs.request_cancel(david.db_path, run.id)

    with pytest.raises(runs.RunCancelled):
        workers.rank_all(
            david.db_path,
            cfg=_cfg(),
            prefs=load_prefs(david.prefs_path),
            resume_path=david.resume_path,
            anthropic_client=client,
            progress=stop_at,
        )

    client.messages.create.assert_not_called()
    [run] = runs.list_runs(david.db_path)
    assert (run.status, run.summary) == ("cancelled", "Scored 1 jobs. Skipped the AI double-check.")


# --- rerank and tailor --------------------------------------------------------


def _ask_to_stop_when_started(db: Path, kind: str) -> Callable[[str], None]:
    def progress(_message: str) -> None:
        run = runs.active(db, kind)
        assert run is not None
        runs.request_cancel(db, run.id)

    return progress


def test_rerank_stops_before_sending_anything(david: Profile) -> None:
    job = store_db.upsert_job(david.db_path, _raw("alpha", 0))
    client = MagicMock()
    with pytest.raises(runs.RunCancelled):
        workers.rerank_selected(
            david.db_path,
            [job.id],
            cfg=_cfg(),
            prefs=load_prefs(david.prefs_path),
            resume_path=david.resume_path,
            anthropic_client=client,
            progress=_ask_to_stop_when_started(david.db_path, "rerank"),
        )
    client.messages.create.assert_not_called()
    assert runs.list_runs(david.db_path)[0].status == "cancelled"


def test_tailor_stops_before_the_api_call(david: Profile) -> None:
    job = store_db.upsert_job(david.db_path, _raw("alpha", 0))
    client = MagicMock()
    real_log = runs.log

    def log_then_stop(db: Path, run_id: int, message: str, level: str = "info") -> None:
        real_log(db, run_id, message, level)
        runs.request_cancel(db, run_id)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(runs, "log", log_then_stop)
        with pytest.raises(runs.RunCancelled):
            workers.tailor_one(
                david.db_path,
                job.id,
                cfg=_cfg(),
                prefs=load_prefs(david.prefs_path),
                resume_path=david.resume_path,
                output_root=david.output_dir,
                anthropic_client=client,
            )
    client.messages.create.assert_not_called()
    [run] = runs.list_runs(david.db_path)
    assert (run.status, run.summary) == ("cancelled", "Stopped before writing anything.")
    assert not david.output_dir.exists() or not any(david.output_dir.iterdir())
