"""The free cosine rank that runs on its own after a successful fetch."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shortlist.config import DEFAULT_CONFIG_YAML
from shortlist.store import runs
from shortlist.store.db import migrate
from shortlist_tui import workers


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    path = tmp_path / "db.sqlite"
    migrate(path)
    return path


@pytest.fixture
def ready(tmp_path: Path, db: Path) -> Path:
    """A config.yaml and a resume exist; returns the resume path."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(DEFAULT_CONFIG_YAML)
    resume = tmp_path / "resume.md"
    resume.write_text("# Resume\n")
    return resume


def test_runs_a_cosine_only_rank(db: Path, ready: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rank_all = MagicMock(return_value="cosine_scored=3")
    monkeypatch.setattr(workers, "rank_all", rank_all)
    prefs = MagicMock()

    assert workers.auto_rank(db, prefs, ready) == "cosine_scored=3"
    _args, kwargs = rank_all.call_args
    assert kwargs["anthropic_client"] is None  # never the paid rerank
    assert kwargs["resume_path"] == ready
    assert kwargs["prefs"] is prefs


def test_skips_without_config_yaml(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rank_all = MagicMock()
    monkeypatch.setattr(workers, "rank_all", rank_all)
    resume = tmp_path / "resume.md"
    resume.write_text("x")
    assert "skipped" in workers.auto_rank(db, MagicMock(), resume)
    rank_all.assert_not_called()


def test_skips_without_a_resume(db: Path, ready: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rank_all = MagicMock()
    monkeypatch.setattr(workers, "rank_all", rank_all)
    ready.unlink()
    assert "skipped" in workers.auto_rank(db, MagicMock(), ready)
    rank_all.assert_not_called()


def test_skips_while_a_rank_is_already_running(
    db: Path, ready: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rank_all = MagicMock()
    monkeypatch.setattr(workers, "rank_all", rank_all)
    runs.start(db, "rank")
    assert "already running" in workers.auto_rank(db, MagicMock(), ready)
    rank_all.assert_not_called()
