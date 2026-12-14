"""Study list on the job detail page."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from shortlist import paths, profiles
from shortlist.config import DEFAULT_CONFIG_YAML
from shortlist.models import RawJob
from shortlist.profiles import Profile
from shortlist.store import runs
from shortlist.store.db import upsert_job
from shortlist_web.app import create_app

ITEMS = [
    {"requirement": "PACS admin", "status": "have", "evidence": "Ran PACS QA", "study": ""},
    {
        "requirement": "Workflow analysis",
        "status": "reframe",
        "evidence": "Reordered MRI protocols to cut backlog",
        "study": "",
    },
    {
        "requirement": "HL7 <script>alert(1)</script>",
        "status": "learn",
        "evidence": "",
        "study": "HL7 v2 message basics (ADT, ORM, ORU)",
    },
]


@pytest.fixture
def setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, Profile, int, MagicMock]:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    prof = profiles.create("test", "Test Person")
    paths.config_path().write_text(DEFAULT_CONFIG_YAML)
    prof.resume_path.write_text("MRI technologist. Ran PACS QA.")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    msg = MagicMock()
    msg.content = [MagicMock(text=json.dumps(ITEMS))]
    msg.usage.input_tokens = 1000
    msg.usage.output_tokens = 300
    fake = MagicMock()
    fake.messages.create.return_value = msg
    # The route imports Anthropic lazily, so patch the SDK's own symbol.
    monkeypatch.setattr("anthropic.Anthropic", lambda **_kw: fake)

    jid = upsert_job(
        prof.db_path,
        RawJob(
            source="greenhouse",
            external_id="n:1",
            company="Northside",
            title="Imaging IT Analyst",
            url="https://example.com/1",
            posted_at=datetime(2026, 11, 1, tzinfo=UTC),
            location="Atlanta, GA",
            remote=False,
            description_md="Support PACS.",
        ),
    ).id
    return TestClient(create_app()), prof, jid, fake


def test_detail_offers_make_button_before_any_list(setup) -> None:  # type: ignore[no-untyped-def]
    tc, _prof, jid, _fake = setup
    r = tc.get(f"/p/test/job/{jid}")
    assert r.status_code == 200
    assert "Make study list" in r.text
    assert f'hx-post="/p/test/job/{jid}/study"' in r.text


def test_post_renders_three_groups_escaped(setup) -> None:  # type: ignore[no-untyped-def]
    tc, _prof, jid, _fake = setup
    r = tc.post(f"/p/test/job/{jid}/study")
    assert r.status_code == 200
    assert "Have" in r.text
    assert "Say it differently" in r.text
    assert "Learn" in r.text
    assert "Ran PACS QA" in r.text
    assert "HL7 v2 message basics (ADT, ORM, ORU)" in r.text
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;" in r.text
    assert "Redo" in r.text


def test_detail_shows_saved_list_and_stale_note(setup) -> None:  # type: ignore[no-untyped-def]
    tc, prof, jid, _fake = setup
    tc.post(f"/p/test/job/{jid}/study")
    r = tc.get(f"/p/test/job/{jid}")
    assert "Reordered MRI protocols" in r.text
    assert "Resume changed since this was made" not in r.text

    prof.resume_path.write_text("A newer resume.")
    r = tc.get(f"/p/test/job/{jid}")
    assert "Resume changed since this was made" in r.text


def test_post_records_study_run(setup) -> None:  # type: ignore[no-untyped-def]
    tc, prof, jid, _fake = setup
    tc.post(f"/p/test/job/{jid}/study")
    assert runs.list_runs(prof.db_path)[0].kind == "study"


def test_post_without_api_key_shows_error(setup, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    tc, _prof, jid, fake = setup
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    r = tc.post(f"/p/test/job/{jid}/study")
    assert r.status_code == 400
    assert "ANTHROPIC_API_KEY not set" in r.text
    fake.messages.create.assert_not_called()


def test_post_with_malformed_output_shows_error(setup) -> None:  # type: ignore[no-untyped-def]
    tc, _prof, jid, fake = setup
    bad = MagicMock()
    bad.content = [MagicMock(text="not json")]
    bad.usage.input_tokens = 10
    bad.usage.output_tokens = 5
    fake.messages.create.return_value = bad
    r = tc.post(f"/p/test/job/{jid}/study")
    assert r.status_code == 502
    assert "Could not make a study list" in r.text


def test_post_unknown_job_is_404(setup) -> None:  # type: ignore[no-untyped-def]
    tc, _prof, _jid, _fake = setup
    assert tc.post("/p/test/job/999/study").status_code == 404


def test_costs_page_counts_study_spend(setup) -> None:  # type: ignore[no-untyped-def]
    tc, _prof, jid, _fake = setup
    tc.post(f"/p/test/job/{jid}/study")
    tc.post(f"/p/test/job/{jid}/study")  # a redo still counts its own spend
    r = tc.get("/p/test/costs")
    assert '<th scope="row">Study lists</th><td class="num">2</td>' in r.text
    # Two Haiku calls at 1000 in / 300 out tokens each: 2 * $0.0020.
    assert "$0.0040" in r.text


def test_have_evidence_missing_from_resume_is_marked(setup) -> None:  # type: ignore[no-untyped-def]
    tc, prof, jid, _fake = setup
    r = tc.post(f"/p/test/job/{jid}/study")
    assert "not found in resume" not in r.text

    prof.resume_path.write_text("MRI technologist.")
    r = tc.post(f"/p/test/job/{jid}/study")
    assert "not found in resume" in r.text
