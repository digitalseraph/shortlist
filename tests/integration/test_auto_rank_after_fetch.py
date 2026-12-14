"""A successful fetch is followed by the free cosine rank, in web, TUI and CLI."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import shortlist_tui.workers as workers
from shortlist import profiles
from shortlist.cli import app as cli_app
from shortlist.config import DEFAULT_CONFIG_YAML
from shortlist.profiles import Profile
from shortlist.store import runs
from shortlist_web.app import create_app

runner = CliRunner()


@pytest.fixture
def david(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Profile:
    """A person ready to fetch and rank: a source on, a resume, a config.yaml."""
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
def rank_all(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stand-in for the real rank (which would load the embedding model)."""
    fake = MagicMock(return_value="cosine_scored=0")
    monkeypatch.setattr(workers, "rank_all", fake)
    return fake


# --- web ----------------------------------------------------------------------


def test_web_fetch_then_ranks_for_free(
    david: Profile, rank_all: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    monkeypatch.setattr(
        "shortlist_web.routes.actions.fetch_all",
        lambda db, prefs, **_kw: order.append("fetch") or "fetched 2 jobs",
    )
    rank_all.side_effect = lambda db, **kw: order.append("rank") or "cosine_scored=2"
    client = TestClient(create_app())

    assert client.post("/p/david/fetch").status_code == 200

    assert order == ["fetch", "rank"]
    _args, kwargs = rank_all.call_args
    assert kwargs["anthropic_client"] is None
    log = [msg for slug, _t, msg in client.app.state.task_log if slug == "david"]
    assert "auto-rank done: cosine_scored=2" in log
    assert client.app.state.run_claims == set()


def test_web_failed_fetch_does_not_rank(
    david: Profile, rank_all: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: object, **_kw: object) -> str:
        raise RuntimeError("network down")

    monkeypatch.setattr("shortlist_web.routes.actions.fetch_all", broken)
    client = TestClient(create_app())
    client.post("/p/david/fetch")
    rank_all.assert_not_called()


# --- CLI ----------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI builds real sources; give it none so nothing goes online."""
    monkeypatch.setattr("shortlist.cli._build_sources", lambda _prefs: [])


def test_cli_fetch_ranks_afterwards(david: Profile, rank_all: MagicMock) -> None:
    result = runner.invoke(cli_app, ["fetch", "-p", "david"])
    assert result.exit_code == 0, result.output
    rank_all.assert_called_once()
    assert rank_all.call_args.kwargs["anthropic_client"] is None
    assert "cosine_scored=0" in result.output


def test_cli_fetch_no_rank_skips_it(david: Profile, rank_all: MagicMock) -> None:
    result = runner.invoke(cli_app, ["fetch", "--no-rank", "-p", "david"])
    assert result.exit_code == 0, result.output
    rank_all.assert_not_called()


def test_cli_auto_rank_is_its_own_run(david: Profile, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real rank_all records a "rank" run next to the "fetch" one."""
    monkeypatch.setattr(workers, "_rank_all", lambda *_a, **_kw: "cosine_scored=0")
    runner.invoke(cli_app, ["fetch", "-p", "david"])
    kinds = [run.kind for run in runs.list_runs(david.db_path)]
    assert kinds == ["rank", "fetch"]


# --- TUI ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tui_fetch_ranks_afterwards(
    david: Profile, rank_all: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shortlist_tui.app as app_mod

    monkeypatch.setattr(app_mod, "fetch_all", lambda *_a, **_kw: "fetched 0 jobs")
    async with app_mod.ShortlistApp(profile=david).run_test() as pilot:
        await pilot.pause()
        await pilot.press("f")
        await pilot.app.workers.wait_for_complete()
    rank_all.assert_called_once()
    assert rank_all.call_args.kwargs["anthropic_client"] is None
