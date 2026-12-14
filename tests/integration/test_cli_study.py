import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

import shortlist.cli as cli_mod
from shortlist import profiles
from shortlist.cli import app
from shortlist.models import RawJob
from shortlist.store.db import upsert_job
from shortlist.study import load_study_list

runner = CliRunner()

ITEMS = [
    {"requirement": "PACS admin", "status": "have", "evidence": "Ran PACS QA", "study": ""},
    {"requirement": "Workflow", "status": "reframe", "evidence": "Cut backlog", "study": ""},
    {"requirement": "HL7", "status": "learn", "evidence": "", "study": "HL7 v2 basics [ADT]"},
]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[profiles.Profile, int]:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("dana", "Dana")
    runner.invoke(app, ["config", "init"])
    prof.resume_path.write_text("MRI technologist.")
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
    return prof, jid


def _fake_anthropic(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    msg = MagicMock()
    msg.content = [MagicMock(text=json.dumps(ITEMS))]
    msg.usage.input_tokens = 1000
    msg.usage.output_tokens = 300
    fake = MagicMock()
    fake.messages.create.return_value = msg
    monkeypatch.setattr(cli_mod, "Anthropic", lambda **_kw: fake)
    return fake


def test_cli_study_prints_groups_and_saves(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    prof, jid = env
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    _fake_anthropic(monkeypatch)

    result = runner.invoke(app, ["study", str(jid), "-p", "dana"])

    assert result.exit_code == 0, result.output
    assert "Have" in result.output
    assert "Say it differently" in result.output
    assert "Learn" in result.output
    assert "Ran PACS QA" in result.output
    # LLM text is printed literally, not parsed as Rich markup.
    assert "HL7 v2 basics [ADT]" in result.output
    assert load_study_list(prof.db_path, jid) is not None


def test_cli_study_without_key_fails(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _prof, jid = env
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = runner.invoke(app, ["study", str(jid)])
    assert result.exit_code == 2
    assert "ANTHROPIC_API_KEY not set" in result.output


def test_cli_study_unknown_job_fails(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    _fake_anthropic(monkeypatch)
    result = runner.invoke(app, ["study", "999"])
    assert result.exit_code == 1
    assert "not found" in result.output
