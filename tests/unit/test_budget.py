"""Daily and monthly AI spend limits, summed across every person."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from shortlist import budget, profiles
from shortlist.config import BudgetConfig
from shortlist.models import RawJob
from shortlist.store import db as store_db

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)


def _rank_cost(db: Path, when: datetime, cost: float) -> None:
    with store_db.connect(db) as conn:
        conn.execute(
            "INSERT INTO scoring_runs (started_at, model, cost_usd) VALUES (?, 'haiku', ?)",
            (store_db._utc_iso(when), cost),
        )


def _tailor_cost(db: Path, when: datetime, cost: float) -> None:
    raw = RawJob(
        source="greenhouse",
        external_id=f"gh_{when.timestamp()}",
        company="Acme",
        title="Engineer",
        url="https://example.com/1",
        posted_at=when,
    )
    job_id = store_db.upsert_job(db, raw).id
    with store_db.connect(db) as conn:
        conn.execute(
            "INSERT INTO tailor_outputs (job_id, output_dir, rendered_at, cost_usd) "
            "VALUES (?, '/tmp/x', ?, ?)",
            (job_id, store_db._utc_iso(when), cost),
        )


def test_spend_sums_rank_tailor_and_study_across_people() -> None:
    david = profiles.create("david", "David")
    alex = profiles.create("alex", "Alex")
    _rank_cost(david.db_path, NOW - timedelta(hours=1), 1.0)
    _tailor_cost(alex.db_path, NOW - timedelta(hours=2), 2.0)
    store_db.log_event(alex.db_path, job_id=None, type="study.complete", cost_usd=0.5, when=NOW)
    # Earlier this month, and last month.
    _rank_cost(david.db_path, NOW - timedelta(days=3), 4.0)
    _rank_cost(david.db_path, NOW - timedelta(days=30), 100.0)

    used = budget.spend(NOW)
    assert used.today == pytest.approx(3.5)
    assert used.month == pytest.approx(7.5)


def test_under_the_limits_is_allowed() -> None:
    david = profiles.create("david", "David")
    _rank_cost(david.db_path, NOW, 1.0)
    assert budget.over_budget(BudgetConfig(daily_usd=5, monthly_usd=60), NOW) is None


def test_reaching_the_daily_limit_pauses_paid_calls() -> None:
    david = profiles.create("david", "David")
    _rank_cost(david.db_path, NOW, 5.0)
    message = budget.over_budget(BudgetConfig(daily_usd=5, monthly_usd=60), NOW)
    assert message is not None and "daily budget" in message


def test_reaching_the_monthly_limit_pauses_paid_calls() -> None:
    david = profiles.create("david", "David")
    _rank_cost(david.db_path, NOW - timedelta(days=5), 60.0)
    message = budget.over_budget(BudgetConfig(daily_usd=5, monthly_usd=60), NOW)
    assert message is not None and "monthly budget" in message


def test_zero_means_no_limit() -> None:
    david = profiles.create("david", "David")
    _rank_cost(david.db_path, NOW, 500.0)
    assert budget.over_budget(BudgetConfig(daily_usd=0, monthly_usd=0), NOW) is None
    assert budget.over_budget(BudgetConfig(), NOW) is None


def test_check_raises_with_the_message() -> None:
    from shortlist.config import Config

    david = profiles.create("david", "David")
    _rank_cost(david.db_path, NOW, 9.0)
    cfg = Config.model_validate(
        {
            "anthropic": {},
            "budget": {"daily_usd": 5},
            "paths": {},
            "ranker": {"embedding_model": "x", "rerank_model": "y"},
            "tailor": {"model": "z"},
        }
    )
    with pytest.raises(budget.BudgetExceededError, match="daily budget"):
        budget.check(cfg, NOW)
