"""The Settings page suggests titles and adds one with a click."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.config import load_prefs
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
                "titles": ["PACS"],
                "locations": ["Atlanta"],
                "remote_ok": True,
                "comp_floor_usd": 0,
                "exclude_keywords": [],
                "seniority": [],
                "description_keywords": ["Epic Radiant"],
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
            title="Sr. Application Coordinator (Radiant)",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
            location="Atlanta, GA",
            description_md="Supports Epic Radiant for imaging.",
        ),
    )
    return TestClient(create_app())


def test_settings_page_lists_suggested_titles(client: TestClient) -> None:
    page = client.get("/p/sam/settings").text
    assert "<h2>Suggested titles</h2>" in page
    assert 'value="Application Coordinator"' in page
    assert 'action="/p/sam/settings/titles/add"' in page


def test_add_appends_title_with_backup(client: TestClient) -> None:
    path = profiles.load("sam").prefs_path
    before = path.read_text()
    r = client.post("/p/sam/settings/titles/add", data={"title": "Application Coordinator"})
    assert r.status_code == 200
    assert load_prefs(path).titles == ["PACS", "Application Coordinator"]
    assert (path.parent / "prefs.yaml.bak").read_text() == before
    # Now matched by a title, so no longer suggested.
    assert 'value="Application Coordinator"' not in r.text


def test_add_skips_a_title_already_listed(client: TestClient) -> None:
    client.post("/p/sam/settings/titles/add", data={"title": "pacs"})
    assert load_prefs(profiles.load("sam").prefs_path).titles == ["PACS"]


def test_no_section_without_suggestions(client: TestClient, tmp_path: Path) -> None:
    profiles.create("kat", "Katherine")  # no jobs database yet
    assert "<h2>Suggested titles</h2>" not in client.get("/p/kat/settings").text
