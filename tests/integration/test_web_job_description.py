"""Job descriptions come from job boards, so the detail page sanitizes them."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist_web.app import create_app


def _detail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, description: str) -> str:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    prof = profiles.create("sam", "Sam")
    store_db.migrate(prof.db_path)
    job = store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="remoteok",
            external_id="1",
            company="Acme",
            title="PACS Administrator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
            description_md=description,
        ),
    )
    r = TestClient(create_app()).get(f"/p/sam/job/{job.id}")
    assert r.status_code == 200
    return r.text


def test_script_and_event_handlers_do_not_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _detail(
        tmp_path,
        monkeypatch,
        '<p>Support PACS.</p><script>alert(1)</script><img src="x" onerror="alert(2)">'
        '<a href="javascript:alert(3)">apply</a>',
    )
    assert "<script>alert(1)" not in page
    assert "onerror" not in page
    assert "javascript:" not in page
    assert "<p>Support PACS.</p>" in page


def test_lists_and_plain_text_line_breaks_stay_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _detail(
        tmp_path, monkeypatch, "Duties:\nRun PACS QA & reports\n<ul><li>HL7</li></ul>"
    )
    assert "Duties:\nRun PACS QA &amp; reports" in page
    assert "<ul><li>HL7</li></ul>" in page
