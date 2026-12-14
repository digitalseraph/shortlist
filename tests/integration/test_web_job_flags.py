"""Job flags show on the job detail page and in the job list."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist_web.app import create_app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    prof = profiles.create("sam", "Sam")
    prof.prefs_path.write_text(
        yaml.safe_dump(
            {
                "titles": ["Coordinator"],
                "locations": ["Atlanta"],
                "remote_ok": True,
                "comp_floor_usd": 0,
                "exclude_keywords": [],
                "seniority": [],
            }
        )
    )
    store_db.migrate(prof.db_path)
    store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="workday",
            external_id="1",
            company="Piedmont",
            title="Application Coordinator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
            location="Atlanta, GA",
            description_md="Expected to be on-call periodically on a 24/7 basis.",
        ),
    )
    return TestClient(create_app())


def _job_id() -> int:
    return store_db.list_jobs(profiles.load("sam").db_path)[0].id


def test_job_detail_shows_flags(client: TestClient) -> None:
    page = client.get(f"/p/sam/job/{_job_id()}").text
    assert 'class="flag flag-caution"' in page
    assert "On-call or 24/7" in page


def test_job_list_shows_flags(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    assert "On-call or 24/7" in page
