"""Jobs list controls: the AI double-check waits for a tick, ages read as words."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist_web.app import create_app


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("sam", "Sam")
    prof.prefs_path.write_text(
        yaml.safe_dump({"titles": ["PACS"], "remote_ok": True, "seniority": []})
    )
    store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="workday",
            external_id="1",
            company="Wellstar",
            title="PACS Administrator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC) - timedelta(days=2, hours=1),
            remote=True,
        ),
    )
    return prof


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


def test_double_check_button_starts_disabled(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    button = re.search(r'<button[^>]*id="rerank-selected"[^>]*>', page)
    assert button is not None
    assert " disabled" in button.group(0)
    assert 'aria-describedby="rerank-hint"' in button.group(0)
    assert "Tick jobs first." in page


def test_double_check_with_nothing_ticked_is_refused(client: TestClient) -> None:
    r = client.post("/p/sam/rank/selected")
    assert r.status_code == 400
    assert "Tick at least one job" in r.text


def test_posted_age_reads_as_words(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    assert ">2 days ago</time>" in page


@pytest.mark.parametrize("query", ["min_score=&remote_only=true", "min_score=abc", "max_age_days="])
def test_blank_or_bad_numbers_in_filters_are_ignored(client: TestClient, query: str) -> None:
    """An empty "Lowest match" box sends min_score= ; that must not be a 422."""
    r = client.get(f"/p/sam/?{query}", headers={"HX-Request": "true", "HX-Target": "job-tbody"})
    assert r.status_code == 200
