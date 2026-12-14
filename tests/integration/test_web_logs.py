"""The Logs page lists each person's saved fetch / rank / tailor runs."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.store import runs
from shortlist_web.app import create_app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    return TestClient(create_app())


def test_logs_page_shows_runs_and_their_lines(client: TestClient) -> None:
    prof = profiles.create("sam", "Sam")
    with runs.recorded_run(prof.db_path, "fetch") as rec:
        rec("fetch[linkedin]: starting…")
        rec.summary = "fetched 0 jobs"

    r = client.get("/p/sam/logs")
    assert r.status_code == 200
    assert "Fetched 0 jobs." in r.text
    assert "Job search" in r.text
    assert "fetch[linkedin]: starting…" in r.text


def test_logs_page_only_shows_this_persons_runs(client: TestClient) -> None:
    sam = profiles.create("sam", "Sam")
    profiles.create("alex", "Alex")
    with runs.recorded_run(sam.db_path, "fetch") as rec:
        rec.summary = "sam's fetch"

    assert "sam&#39;s fetch" not in client.get("/p/alex/logs").text
    assert "No runs yet" in client.get("/p/alex/logs").text


def test_logs_page_escapes_log_text(client: TestClient) -> None:
    """Error text can echo scraped HTML; it must never render as markup."""
    prof = profiles.create("sam", "Sam")
    with runs.recorded_run(prof.db_path, "fetch") as rec:
        rec("<script>alert(1)</script>")

    assert "<script>alert(1)</script>" not in client.get("/p/sam/logs").text


def test_nav_links_to_logs(client: TestClient) -> None:
    profiles.create("sam", "Sam")
    assert 'href="/p/sam/logs"' in client.get("/p/sam/resume").text


def test_logs_use_plain_words_for_kind_status_and_summary(client: TestClient) -> None:
    prof = profiles.create("sam", "Sam")
    run_id = runs.start(prof.db_path, "rank")
    runs.finish(prof.db_path, run_id, "ok", "cosine_scored=7 llm_reranked=0 cost=$0.0000")
    run_id = runs.start(prof.db_path, "tailor")
    runs.finish(prof.db_path, run_id, "error", "rate limited")
    page = client.get("/p/sam/logs").text
    assert '<span class="log-kind">Scoring</span>' in page
    assert "Scored 7 jobs." in page
    assert "cosine_scored" not in page
    assert '<span class="badge state-error">Failed</span>' in page
    assert '<span class="badge state-on">Done</span>' in page
    assert '<span class="log-when">today at' in page
