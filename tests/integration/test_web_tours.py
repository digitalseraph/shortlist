"""Walkthroughs: Show me how on each page, their steps, and the list on the help page."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import soupsieve
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist_web import tours
from shortlist_web.app import create_app

# Each walkthrough's page, as /p/sam sees it ("{job}" is filled in by `job_id`).
PAGES = {
    "start": "/p/sam/start",
    "jobs": "/p/sam/",
    "job": "/p/sam/job/{job}",
    "add_job": "/p/sam/jobs/new",
    "applications": "/p/sam/applications",
    "resume": "/p/sam/resume",
    "sources": "/p/sam/sources",
    "preferences": "/p/sam/settings",
    "costs": "/p/sam/costs",
    "logs": "/p/sam/logs",
    "help": "/p/sam/help",
    "people": "/profiles",
    "logins": "/logins",
}


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    return profiles.create("sam", "Sam")


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


@pytest.fixture
def job_id(prof: profiles.Profile) -> int:
    """One tailored job, so the table, the board and a job's page have something to show."""
    raw = RawJob(
        source="hn_who_hiring",
        external_id="1",
        company="Acme",
        title="PACS Admin",
        url="https://example.com/1",
        posted_at=datetime.now(UTC),
    )
    job = store_db.upsert_job(prof.db_path, raw)
    store_db.transition_status(prof.db_path, job.id, "tailored")
    return job.id


def _tour_data(html: str) -> dict[str, object] | None:
    found = re.search(r'<script type="application/json" id="tour-data">(.*?)</script>', html, re.S)
    return json.loads(found.group(1)) if found else None


def test_every_walkthrough_has_a_page_here() -> None:
    assert set(PAGES) == set(tours.TOURS)


def test_every_selector_is_valid_css() -> None:
    for tour in tours.TOURS.values():
        for step in tour.steps:
            if step.target:
                soupsieve.compile(step.target)  # raises on a typo


@pytest.mark.parametrize("key", sorted(PAGES))
def test_page_offers_its_walkthrough(client: TestClient, job_id: int, key: str) -> None:
    html = client.get(PAGES[key].format(job=job_id)).text
    assert "data-tour-start" in html
    assert "Show me how" in html
    data = _tour_data(html)
    assert data is not None
    assert data["key"] == key


@pytest.mark.parametrize("key", sorted(PAGES))
def test_every_required_step_finds_its_part(client: TestClient, job_id: int, key: str) -> None:
    # Steps not marked optional must find their part of the page, or the
    # walkthrough would quietly skip them after a template change.
    soup = BeautifulSoup(client.get(PAGES[key].format(job=job_id)).text, "html.parser")
    missing = [
        s.target
        for s in tours.TOURS[key].steps
        if s.target and not s.optional and soup.select_one(s.target) is None
    ]
    assert missing == []


def test_steps_with_data_find_their_parts(client: TestClient, job_id: int) -> None:
    # The optional steps for a job in the list and a card on the board show up once there is one.
    # Sam has no preferences that fit the job, so ask for hidden jobs too.
    soup = BeautifulSoup(client.get("/p/sam/?show_unfit=true").text, "html.parser")
    for target in ("#job-tbody tr:first-child .score", "#legend", ".job-table thead"):
        assert soup.select_one(target) is not None, target
    board = BeautifulSoup(client.get("/p/sam/applications").text, "html.parser")
    assert board.select_one(".app-card") is not None


def test_the_full_tour_runs_in_page_order(client: TestClient) -> None:
    data = _tour_data(client.get("/p/sam/").text)
    assert data is not None
    stops = data["full"]
    assert isinstance(stops, list)
    assert [s["key"] for s in stops] == list(tours.FULL_TOUR)
    assert stops[0]["href"] == "/p/sam/start"
    # A job's page has no fixed address, so the browser picks the first listed job.
    assert next(s for s in stops if s["key"] == "job")["href"] is None
    assert "people" not in tours.FULL_TOUR and "logins" not in tours.FULL_TOUR


def test_adding_a_person_has_no_walkthrough(client: TestClient) -> None:
    html = client.get("/profiles/new").text
    assert "data-tour-start" not in html
    assert _tour_data(html) is None


def test_help_page_lists_every_walkthrough(client: TestClient, job_id: int) -> None:
    html = client.get("/p/sam/help").text
    assert 'id="walkthroughs"' in html
    assert 'href="/p/sam/start?tour=full"' in html
    for key, path in PAGES.items():
        assert f'href="{path.format(job=job_id)}?tour={key}"' in html


def test_help_explains_the_job_walkthrough_without_jobs(client: TestClient) -> None:
    html = client.get("/p/sam/help").text
    assert "Open any job, then press Show me how." in html
    assert '?tour=job"' not in html


def test_help_link_and_show_me_how_sit_together(client: TestClient) -> None:
    html = client.get("/p/sam/resume").text
    block = re.search(r'<div class="page-help">(.*?)</div>', html, re.S)
    assert block is not None
    assert "Show me how" in block.group(1)
    assert "Help with this page" in block.group(1)
