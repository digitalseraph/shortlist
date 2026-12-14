"""The jobs page hides jobs that fail the person's prefs unless asked."""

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
                "titles": ["PACS"],
                "locations": ["Atlanta"],
                "remote_ok": True,
                "comp_floor_usd": 0,
                "exclude_keywords": [],
                "seniority": [],
            }
        )
    )
    store_db.migrate(prof.db_path)
    for eid, title in (("1", "PACS Administrator"), ("2", "Registered Nurse - PACU")):
        store_db.upsert_job(
            prof.db_path,
            RawJob(
                source="workday",
                external_id=eid,
                company="Wellstar",
                title=title,
                url=f"https://example.com/{eid}",
                posted_at=datetime.now(UTC),
                location="Atlanta, GA",
            ),
        )
    return TestClient(create_app())


def test_jobs_that_dont_fit_are_hidden_by_default(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    assert "PACS Administrator" in page
    assert "Registered Nurse - PACU" not in page
    assert "show 1 that don&#39;t fit" in page or "show 1 that don't fit" in page


def test_show_unfit_brings_them_back(client: TestClient) -> None:
    page = client.get("/p/sam/?show_unfit=true").text
    assert "PACS Administrator" in page
    assert "Registered Nurse - PACU" in page


def test_broken_prefs_show_everything(client: TestClient) -> None:
    profiles.load("sam").prefs_path.write_text("titles: [unclosed\n")
    page = client.get("/p/sam/").text
    assert "Registered Nurse - PACU" in page


@pytest.mark.parametrize("direction", ["desc", "asc"])
def test_unranked_jobs_sort_below_ranked_ones(direction: str) -> None:
    from shortlist_tui.data import JobRow
    from shortlist_web.routes.jobs import _sort_rows

    def row(id_: int, score: int | None) -> JobRow:
        return JobRow(
            id=id_, score=score, company="c", title="t", location="", status="new", url="u"
        )

    out = _sort_rows([row(1, None), row(2, 40), row(3, 90)], "score", direction)
    assert [r.id for r in out] == ([3, 2, 1] if direction == "desc" else [2, 3, 1])
