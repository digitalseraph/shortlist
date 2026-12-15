"""The shared layout: sidebar, current page, activity panel and highlighter."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist_web.app import create_app

PAGES = {
    "/p/sam/": "/p/sam/",
    "/p/sam/applications": "/p/sam/applications",
    "/p/sam/resume": "/p/sam/resume",
    "/p/sam/sources": "/p/sam/sources",
    "/p/sam/settings": "/p/sam/settings",
    "/p/sam/costs": "/p/sam/costs",
    "/p/sam/logs": "/p/sam/logs",
}


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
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
    return prof


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


def _job(prof: profiles.Profile, eid: str, title: str, score: int | None) -> int:
    job = store_db.upsert_job(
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
    if score is not None:
        store_db.update_score(prof.db_path, job.id, score=score, reason="test", model="cosine")
    return job.id


@pytest.mark.parametrize("path", [*PAGES, "job"])
def test_every_page_renders_with_one_current_link(
    client: TestClient, prof: profiles.Profile, path: str
) -> None:
    jid = _job(prof, "1", "PACS Administrator", 80)
    url = f"/p/sam/job/{jid}" if path == "job" else path
    r = client.get(url)
    assert r.status_code == 200
    assert r.text.count('aria-current="page"') == 1
    current = "/p/sam/" if path == "job" else PAGES[path]
    assert f'<a href="{current}" aria-current="page">' in r.text


def test_run_buttons_live_on_the_jobs_page_not_in_the_layout(client: TestClient) -> None:
    jobs = client.get("/p/sam/").text
    assert "Find new jobs" in jobs
    assert "Score jobs" in jobs
    resume = client.get("/p/sam/resume").text
    assert "/p/sam/fetch" not in resume
    assert "purge-untailored" not in resume


def test_activity_polls_only_while_a_run_is_going(
    client: TestClient, prof: profiles.Profile
) -> None:
    idle = client.get("/p/sam/activity").text
    assert "every" not in idle

    run_id = runs.start(prof.db_path, "fetch")
    runs.log(prof.db_path, run_id, "fetch: 2 sources configured")
    runs.log(prof.db_path, run_id, "fetch[workday]: +3 jobs")
    busy = client.get("/p/sam/activity").text
    assert 'hx-trigger="run-started from:body, every 2s"' in busy
    assert "Finding new jobs for Sam. 1 of 2 sources done." in busy

    runs.finish(prof.db_path, run_id, "ok", "fetched 3 jobs")
    done = client.get("/p/sam/activity?was_running=1")
    assert done.headers.get("HX-Trigger") == "run-finished"
    assert "every" not in done.text
    assert "Finished finding new jobs. Fetched 3 jobs." in done.text

    later = client.get("/p/sam/activity")
    assert "HX-Trigger" not in later.headers
    assert "Last job search: today at" in later.text


def test_activity_details_stay_open_across_polls(
    client: TestClient, prof: profiles.Profile
) -> None:
    """The panel re-renders every 2 s; an opened Details must not snap shut."""
    run_id = runs.start(prof.db_path, "fetch")
    runs.log(prof.db_path, run_id, "fetch: 2 sources configured")

    closed = client.get("/p/sam/activity").text
    assert '<details aria-live="off">' in closed
    # Each poll reports whether Details is open, so the next render matches.
    assert "hx-vals=" in closed and "details_open" in closed

    opened = client.get("/p/sam/activity?details_open=1").text
    assert '<details aria-live="off" open>' in opened


def test_a_started_run_wakes_the_activity_panel(
    client: TestClient, prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shortlist_web.routes.actions._fetch_then_rank", lambda *a: None)
    data = yaml.safe_load(prof.prefs_path.read_text())
    prof.prefs_path.write_text(yaml.safe_dump({**data, "hn_enabled": True}))
    r = client.post("/p/sam/fetch")
    assert r.status_code == 200
    assert r.headers["HX-Trigger"] == "run-started"
    assert "Finding new jobs." in r.text


def test_highlighter_marks_only_strong_jobs_that_fit(
    client: TestClient, prof: profiles.Profile
) -> None:
    _job(prof, "1", "PACS Administrator", 88)
    _job(prof, "2", "PACS Analyst", 60)
    _job(prof, "3", "Registered Nurse", 95)  # strong, but doesn't fit
    page = client.get("/p/sam/?show_unfit=true").text
    rows = page.split('<tbody id="job-tbody">', 1)[1]  # past the legend's own example
    assert rows.count('class="hl"') == 1
    assert '<span class="hl">88<span class="visually-hidden"> strong match</span>' in page


def test_static_font_and_license_are_served(client: TestClient) -> None:
    font = client.get("/static/fonts/AtkinsonHyperlegibleNext-Regular.woff2")
    assert font.status_code == 200
    assert client.get("/static/fonts/OFL.txt").status_code == 200


@pytest.mark.parametrize("path", [*PAGES, "/p/sam/start"])
def test_pages_do_not_name_the_ai_vendor(
    client: TestClient, prof: profiles.Profile, path: str
) -> None:
    _job(prof, "1", "PACS Administrator", 80)
    page = client.get(path).text
    # Config values like ANTHROPIC_API_KEY may appear; the vendor's names may not.
    assert "Claude" not in page
    assert "Anthropic" not in page


def _nav_count(page: str, href: str) -> str | None:
    """The count badge on the sidebar link to `href`, or None when it has none."""
    link = re.search(rf'<a href="{re.escape(href)}"[^>]*>(.*?)</a>', page, re.S)
    assert link is not None
    count = re.search(r'<span class="nav-count">(\d+)', link.group(1))
    return count.group(1) if count else None


def test_sidebar_counts_jobs_that_fit_and_open_applications(
    client: TestClient, prof: profiles.Profile
) -> None:
    fits = _job(prof, "1", "PACS Administrator", 88)
    _job(prof, "2", "PACS Analyst", None)
    rejected = _job(prof, "3", "PACS Lead", 70)
    _job(prof, "4", "Registered Nurse", 95)  # doesn't fit the titles
    store_db.transition_status(prof.db_path, fits, "applied")
    store_db.transition_status(prof.db_path, fits, "screen")
    store_db.transition_status(prof.db_path, fits, "interview")
    store_db.transition_status(prof.db_path, rejected, "applied")
    store_db.transition_status(prof.db_path, rejected, "rejected")

    page = client.get("/p/sam/resume").text
    assert _nav_count(page, "/p/sam/") == "3"
    # Interview counts as in play; rejected doesn't.
    assert _nav_count(page, "/p/sam/applications") == "1"


def test_sidebar_hides_zero_counts(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    assert _nav_count(page, "/p/sam/") is None
    assert _nav_count(page, "/p/sam/applications") is None


def test_people_page_keeps_the_sidebar_with_people_current(
    client: TestClient, prof: profiles.Profile
) -> None:
    page = client.get("/profiles").text
    assert '<a href="/profiles" aria-current="page">' in page
    assert page.count('aria-current="page"') == 1
    assert 'id="person-switcher"' in page


def test_stylesheet_link_carries_the_file_version(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    version = client.app.state.static_versions["style.css"]  # type: ignore[attr-defined]
    assert f'href="/static/style.css?v={version}"' in page
    assert client.get(f"/static/style.css?v={version}").status_code == 200
