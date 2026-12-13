from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

from shortlist.config import Config, Prefs
from shortlist.models import RawJob
from shortlist.store.db import migrate, upsert_job
from shortlist_tui.workers import fetch_all, tailor_one


def _prefs(**ov) -> Prefs:
    base = dict(
        titles=["Senior Backend Engineer"],
        locations=["Remote"],
        remote_ok=True,
        comp_floor_usd=180000,
        exclude_keywords=[],
        seniority=["senior"],
        greenhouse_companies=[],
    )
    base.update(ov)
    return Prefs.model_validate(base)


def test_fetch_all_empty_prefs_returns_zero(tmp_path: Path):
    db = tmp_path / "db.sqlite"
    migrate(db)
    msg = fetch_all(db, _prefs())
    assert "fetched 0 jobs" in msg


def test_fetch_all_saves_a_run_with_its_lines(tmp_path: Path):
    from shortlist.store import runs

    db = tmp_path / "db.sqlite"
    migrate(db)
    seen: list[str] = []
    fetch_all(db, _prefs(), progress=seen.append)

    [run] = runs.list_runs(db)
    assert (run.kind, run.status, run.summary) == ("fetch", "ok", "fetched 0 jobs")
    assert [line.message for line in runs.lines(db, run.id)] == seen  # same lines, both places


def test_tailor_one_writes_outputs(tmp_path: Path):
    db = tmp_path / "db.sqlite"
    migrate(db)
    job = upsert_job(
        db,
        RawJob(
            source="greenhouse",
            external_id="acme:1",
            company="Acme",
            title="Senior Backend Engineer",
            url="https://example.com/1",
            posted_at=datetime(2026, 4, 25, 9, 0, tzinfo=UTC),
            location="Remote",
            remote=True,
            description_md="Python work.",
        ),
    )
    resume = tmp_path / "resume.md"
    resume.write_text("R")
    out_root = tmp_path / "jobs"

    fixture = Path(__file__).parent.parent / "fixtures/llm_responses/sonnet_tailor_sample.md"
    fake_anth = MagicMock()
    msg = MagicMock()
    msg.content = [MagicMock(text=fixture.read_text())]
    msg.usage.input_tokens = 1500
    msg.usage.output_tokens = 1200
    fake_anth.messages.create.return_value = msg

    cfg = Config.model_validate(
        {
            "anthropic": {"key_source": "env", "key_env_var": "ANTHROPIC_API_KEY"},
            "budget": {"daily_usd": 5.0, "monthly_usd": 60.0},
            "paths": {},
            "sources": {},
            "ranker": {
                "top_k_for_llm_rerank": 30,
                "embedding_model": "bge-small-en-v1.5",
                "rerank_model": "claude-haiku-4-5-20251001",
            },
            "tailor": {"model": "claude-sonnet-4-6", "cover_paragraphs": 3},
        }
    )

    summary = tailor_one(
        db,
        job.id,
        cfg=cfg,
        prefs=_prefs(),
        resume_path=resume,
        output_root=out_root,
        anthropic_client=fake_anth,
    )
    assert "tailored" in summary
    dirs = list(out_root.iterdir())
    assert len(dirs) == 1

    from shortlist.store import runs

    [run] = runs.list_runs(db)
    assert (run.kind, run.status, run.summary) == ("tailor", "ok", summary)


def test_build_sources_adds_school_district_and_usajobs_sources():
    from shortlist.sources.ats.applitrack import AppliTrackSource
    from shortlist.sources.curated.usajobs import USAJobsSource
    from shortlist_tui.workers import _build_sources

    prefs = _prefs(
        applitrack_districts=["glynnco"],
        usajobs_queries=["French teacher"],
        search_locations=["Brunswick, GA"],
    )
    sources = _build_sources(prefs)
    assert [type(s) for s in sources] == [AppliTrackSource, USAJobsSource]
    assert sources[1].search_params()[0]["LocationName"] == "Brunswick, GA"


def test_switched_off_sources_are_not_built_but_keep_their_settings():
    from shortlist.cli import _build_sources as cli_build
    from shortlist_tui.workers import _build_sources as tui_build

    prefs = _prefs(lever_companies=["acme"], ashby_companies=["beta"], disabled_sources=["lever"])
    for build in (cli_build, tui_build):
        assert [s.name for s in build(prefs)] == ["ashby"]
    assert prefs.lever_companies == ["acme"]  # turning it back on restores the list


def test_cli_and_tui_build_the_same_sources():
    from shortlist.cli import _build_sources as cli_build
    from shortlist_tui.workers import _build_sources as tui_build

    # Switch on every source so a new one added to only one builder fails here.
    every: dict[str, object] = {
        name: ["x"]
        for name in Prefs.model_fields
        if name.endswith(("_companies", "_queries", "_districts")) or name == "rss_urls"
    }
    every |= {name: True for name in Prefs.model_fields if name.endswith("_enabled")}
    prefs = _prefs(**every)
    assert [type(s) for s in cli_build(prefs)] == [type(s) for s in tui_build(prefs)]
