"""The help page and its sidebar link."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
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
    return profiles.create("sam", "Sam")


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


def test_help_page_covers_every_page(client: TestClient) -> None:
    r = client.get("/p/sam/help")
    assert r.status_code == 200
    for heading in ("Jobs", "Applications", "Resume", "Sources", "Preferences", "Costs", "Logs"):
        assert f">{heading}</h2>" in r.text


def test_contents_links_point_at_sections(client: TestClient) -> None:
    text = client.get("/p/sam/help").text
    targets = re.findall(r'<a href="#([a-z]+)">', text)
    assert targets, "the contents list is empty"
    for target in targets:
        assert f'id="{target}"' in text


def test_sidebar_links_to_help_and_marks_it_current(client: TestClient) -> None:
    assert 'href="/p/sam/help"' in client.get("/p/sam/").text
    page = client.get("/p/sam/help").text
    assert re.search(r'href="/p/sam/help" aria-current="page"', page)


@pytest.mark.parametrize(
    ("page", "anchor"),
    [
        ("/", "jobs"),
        ("/applications", "applications"),
        ("/resume", "resume"),
        ("/sources", "sources"),
        ("/settings", "preferences"),
        ("/costs", "costs"),
        ("/logs", "logs"),
        ("/start", "how"),
    ],
)
def test_each_page_links_to_its_help_section(client: TestClient, page: str, anchor: str) -> None:
    html = client.get(f"/p/sam{page}").text
    assert f'href="/p/sam/help#{anchor}"' in html
    assert f'id="{anchor}"' in client.get("/p/sam/help").text


def test_people_page_links_to_account_help(client: TestClient) -> None:
    # People passes its own section to page_context, so the link must follow it.
    assert 'href="/p/sam/help#account"' in client.get("/profiles").text


def test_job_page_links_to_its_own_help_section(client: TestClient, prof: profiles.Profile) -> None:
    raw = RawJob(
        source="hn_who_hiring",
        external_id="1",
        company="Acme",
        title="PACS Admin",
        url="https://example.com/1",
        posted_at=datetime.now(UTC),
    )
    job = store_db.upsert_job(prof.db_path, raw)
    assert 'href="/p/sam/help#job"' in client.get(f"/p/sam/job/{job.id}").text


def test_help_page_has_no_link_to_itself(client: TestClient) -> None:
    assert 'class="help-link"' not in client.get("/p/sam/help").text


def test_help_names_the_buttons_people_press(client: TestClient) -> None:
    # The page tells people what to press, so the names must match the real buttons.
    help_text = client.get("/p/sam/help").text
    jobs_page = client.get("/p/sam/").text
    for button in ("Find new jobs", "Score jobs"):
        assert button in jobs_page
        assert button in help_text
