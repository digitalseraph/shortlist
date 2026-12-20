"""Costs: empty state, AI key status, budget left, and $0 rows per person and feature."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import paths, profiles
from shortlist.config import DEFAULT_CONFIG_YAML
from shortlist_web.app import create_app
from shortlist_web.routes.costs import usd

KEY = "SHORTLIST_COSTS_TEST_KEY"
SECRET = "sk-ant-never-shown-1234"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv(KEY, raising=False)
    profiles.create("sam", "Samantha")
    profiles.create("claire", "Claire")
    return TestClient(create_app())


def _config(daily: float = 0, monthly: float = 0) -> None:
    text = DEFAULT_CONFIG_YAML.replace("ANTHROPIC_API_KEY", KEY)
    text = text.replace("daily_usd: 5.00", f"daily_usd: {daily}")
    text = text.replace("monthly_usd: 60.00", f"monthly_usd: {monthly}")
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text(text)


def _spend(slug: str, usd_amount: float, model: str = "claude-haiku-4-5") -> None:
    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(profiles.load(slug).db_path) as conn:
        conn.execute(
            "INSERT INTO scoring_runs (started_at, model, job_count, cost_usd) VALUES (?, ?, 3, ?)",
            (now, model, usd_amount),
        )


def test_no_paid_calls_shows_what_costs_money_and_what_is_free(client: TestClient) -> None:
    _spend("sam", 0.0, model="cosine_only")  # free scoring alone is not a paid call
    page = client.get("/p/sam/costs").text
    assert "No paid AI calls yet" in page
    assert "Double-checking jobs with AI" in page
    assert "Finding new jobs" in page


def test_paid_calls_show_per_feature_rows_including_zero(client: TestClient) -> None:
    _spend("sam", 0.0, model="cosine_only")
    _spend("sam", 0.25)
    page = client.get("/p/sam/costs").text
    assert "No paid AI calls yet." not in page
    assert '<th scope="row">Scoring jobs (free)</th><td class="num">1</td>' in page
    assert (
        '<th scope="row">Scoring with AI</th><td class="num">1</td><td class="num">$0.25</td>'
        in page
    )
    assert '<th scope="row">Tailoring</th><td class="num">0</td><td class="num">$0.00</td>' in page


def test_everyone_table_lists_people_who_spent_nothing(client: TestClient) -> None:
    _spend("sam", 1.5)
    page = client.get("/p/claire/costs").text
    assert "No paid AI calls yet" in page  # Claire's own section
    everyone = page[page.index('<h2 id="everyone">Everyone</h2>') :]
    assert '<th scope="row">Claire</th>' in everyone
    assert '<th scope="row">Samantha</th>' in everyone
    assert everyone.count("$0.00") >= 4  # Claire's three features and total


def test_key_found_never_shows_the_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _config()
    monkeypatch.setenv(KEY, SECRET)
    page = client.get("/p/sam/costs").text
    assert ">Found</p>" in page
    assert f"{KEY} is set where Shortlist runs." in page
    assert SECRET not in page


def test_key_missing_names_the_variable_to_set(client: TestClient) -> None:
    _config()
    page = client.get("/p/sam/costs").text
    assert ">Not found</p>" in page
    assert f"Set {KEY} where Shortlist runs" in page


def test_no_shared_config_is_not_set_up(client: TestClient) -> None:
    page = client.get("/p/sam/costs").text
    assert ">Not set up</p>" in page
    assert "No limit" in page


def test_unreadable_config_says_so(client: TestClient) -> None:
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text("anthropic: [not, a, mapping")
    page = client.get("/p/sam/costs").text
    assert "The shared settings file can't be read. Fix it under Preferences" in page


def test_budget_left_uses_spend_across_everyone(client: TestClient) -> None:
    _config(daily=2, monthly=20)
    _spend("sam", 0.5)
    _spend("claire", 0.25)
    page = client.get("/p/sam/costs").text
    assert '<p class="cost-value">$1.25</p>' in page  # 2.00 - 0.75 today
    assert "left of the daily budget of $2.00. $0.75 spent today." in page
    assert '<p class="cost-value">$19.25</p>' in page


def test_budget_left_never_goes_below_zero(client: TestClient) -> None:
    _config(daily=1)
    _spend("sam", 3.0)
    page = client.get("/p/sam/costs").text
    assert '<p class="cost-value">$0.00</p>' in page
    assert "$3.00 spent today." in page


def test_usd_keeps_tiny_amounts_visible() -> None:
    assert usd(0) == "$0.00"
    assert usd(0.004) == "$0.0040"
    assert usd(3.756) == "$3.76"
