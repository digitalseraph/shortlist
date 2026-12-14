"""Paid AI calls are refused once the daily or monthly budget is spent.

Free cosine ranking is never blocked. Spend is summed across every person.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import shortlist.cli as cli_mod
from shortlist import profiles
from shortlist.cli import app as cli_app
from shortlist.models import RawJob
from shortlist.profiles import Profile
from shortlist.store import db as store_db
from shortlist_web.app import create_app

runner = CliRunner()


def _config(daily: float) -> str:
    return (
        "anthropic:\n  key_source: env\n  key_env_var: ANTHROPIC_API_KEY\n"
        f"budget:\n  daily_usd: {daily}\n  monthly_usd: 0\n"
        "paths: {}\n"
        "ranker:\n  embedding_model: bge-small-en-v1.5\n"
        "  rerank_model: claude-haiku-4-5-20251001\n"
        "tailor:\n  model: claude-sonnet-4-6\n"
    )


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Profile, int]:
    """David is ready for paid calls; Alex already spent $5 today against a $5 limit."""
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cfg = tmp_path / "config" / "config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(_config(daily=5))

    david = profiles.create("david", "David")
    david.resume_path.parent.mkdir(parents=True, exist_ok=True)
    david.resume_path.write_text("# Resume\n")
    raw = RawJob(
        source="greenhouse",
        external_id="gh_1",
        company="Acme",
        title="Engineer",
        url="https://example.com/1",
        posted_at=datetime.now(UTC),
    )
    jid = store_db.upsert_job(david.db_path, raw).id

    alex = profiles.create("alex", "Alex")
    with store_db.connect(alex.db_path) as conn:
        conn.execute(
            "INSERT INTO scoring_runs (started_at, model, cost_usd) VALUES (?, 'haiku', 5.0)",
            (store_db._utc_iso(datetime.now(UTC)),),
        )
    return david, jid


@pytest.fixture
def client(setup: tuple[Profile, int]) -> TestClient:
    return TestClient(create_app())


def _no_limit(tmp_config_home: Path) -> None:
    (tmp_config_home / "config.yaml").write_text(_config(daily=0))


# --- web ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,data",
    [("/rank?mode=llm", {}), ("/rank/selected", {"job_ids": [1]}), ("/tailor/1", {})],
)
def test_web_paid_actions_are_refused_over_budget(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str, data: dict[str, object]
) -> None:
    started = MagicMock()
    for name in ("rank_all", "rerank_selected", "tailor_one"):
        monkeypatch.setattr(f"shortlist_web.routes.actions.{name}", started)
    r = client.post(f"/p/david{path}", data=data)
    assert r.status_code == 400
    assert "daily budget" in r.text
    started.assert_not_called()


def test_web_free_rank_still_runs_over_budget(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ranked = MagicMock(return_value="ranked")
    monkeypatch.setattr("shortlist_web.routes.actions.rank_all", ranked)
    r = client.post("/p/david/rank?mode=no-llm")
    assert r.status_code == 200
    ranked.assert_called_once()


def test_web_study_list_is_refused_over_budget(
    client: TestClient, setup: tuple[Profile, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _david, jid = setup
    called = MagicMock()
    monkeypatch.setattr("shortlist_web.routes.jobs.run_study", called)
    r = client.post(f"/p/david/job/{jid}/study")
    assert r.status_code == 400
    assert "daily budget" in r.text
    called.assert_not_called()


def test_a_zero_limit_never_blocks(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_limit(tmp_path / "config")
    monkeypatch.setattr("shortlist_web.routes.actions.tailor_one", MagicMock(return_value="ok"))
    assert client.post("/p/david/tailor/1").status_code == 200


# --- CLI ----------------------------------------------------------------------


def _anthropic_must_not_be_called(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock()
    monkeypatch.setattr(cli_mod, "Anthropic", fake)
    return fake


@pytest.mark.parametrize("args", [["tailor", "1"], ["study", "1"], ["rank"]])
def test_cli_paid_commands_exit_2_over_budget(
    setup: tuple[Profile, int], monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    fake = _anthropic_must_not_be_called(monkeypatch)
    result = runner.invoke(cli_app, [*args, "-p", "david"])
    assert result.exit_code == 2, result.output
    assert "daily budget" in result.output
    fake.assert_not_called()


def test_cli_rank_over_budget_points_at_the_free_option(
    setup: tuple[Profile, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _anthropic_must_not_be_called(monkeypatch)
    result = runner.invoke(cli_app, ["rank", "-p", "david"])
    assert "--no-llm" in result.output


def test_cli_free_rank_is_not_blocked(
    setup: tuple[Profile, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _anthropic_must_not_be_called(monkeypatch)
    monkeypatch.setattr(cli_mod, "EmbeddingService", MagicMock())
    summary = MagicMock(filtered=0, cosine_top_k=0, llm_scored=0, cost_usd=0.0)
    monkeypatch.setattr(cli_mod, "run_pipeline", MagicMock(return_value=summary))
    result = runner.invoke(cli_app, ["rank", "--no-llm", "-p", "david"])
    assert result.exit_code == 0, result.output


# --- TUI ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tui_rank_over_budget_skips_only_the_paid_rerank(
    setup: tuple[Profile, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    import shortlist_tui.app as app_mod

    david, _jid = setup
    captured: dict[str, object] = {}

    def fake_rank_all(_db: Path, **kwargs: object) -> str:
        captured["client"] = kwargs["anthropic_client"]
        return "ranked"

    monkeypatch.setattr(app_mod, "rank_all", fake_rank_all)
    async with app_mod.ShortlistApp(profile=david).run_test() as pilot:
        await pilot.pause()
        await pilot.press("R")
        await pilot.app.workers.wait_for_complete()
    assert captured == {"client": None}
