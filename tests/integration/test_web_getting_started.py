"""The getting-started page, its sidebar progress, the Jobs card and guided saves."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import paths, profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist_web.app import create_app

RESUME = "# Sam\n\n" + "Ran PACS QA and DICOM routing for two hospitals. " * 6


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    return profiles.create("sam", "Sam")


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


def _finish_setup(prof: profiles.Profile) -> None:
    prof.resume_path.write_text(RESUME)
    data = yaml.safe_load(prof.prefs_path.read_text())
    prof.prefs_path.write_text(
        yaml.safe_dump({**data, "titles": ["PACS Administrator"], "hn_enabled": True})
    )
    job = store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="hn_who_hiring",
            external_id="1",
            company="Wellstar",
            title="PACS Administrator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
        ),
    )
    store_db.update_score(prof.db_path, job.id, score=70, reason="t", model="cosine")


def test_start_page_lists_the_steps_in_order(client: TestClient) -> None:
    r = client.get("/p/sam/start")
    assert r.status_code == 200
    assert "Getting started, Sam" in r.text
    assert "1 of 6 done" in r.text
    order = [r.text.index(t) for t in ("Add your resume", "Say what you want", "Find your first")]
    assert order == sorted(order)
    assert "When you&#39;re ready" in r.text or "When you're ready" in r.text
    assert "Connect AI first." in r.text


def test_sidebar_and_jobs_card_show_progress_while_incomplete(client: TestClient) -> None:
    page = client.get("/p/sam/").text
    assert "Setup 1 of 6" in page
    assert 'class="next-step"' in page
    assert "Next: Add your resume" in page
    assert 'href="/p/sam/resume?from=start"' in page


def test_finished_setup_hides_card_and_progress(client: TestClient, prof: profiles.Profile) -> None:
    _finish_setup(prof)
    page = client.get("/p/sam/").text
    assert "Setup " not in page
    assert 'class="next-step"' not in page
    start = client.get("/p/sam/start").text
    assert "You&#39;re set up" in start or "You're set up" in start


def test_dismiss_hides_and_restore_brings_back(client: TestClient, prof: profiles.Profile) -> None:
    meta = prof.db_path.parent / "profile.yaml"
    r = client.post("/p/sam/start/dismiss", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/p/sam/"
    stored = yaml.safe_load(meta.read_text())
    assert stored == {"display_name": "Sam", "getting_started_dismissed": True}
    page = client.get("/p/sam/").text
    assert "Setup 1 of 6" not in page
    assert 'class="next-step"' not in page
    assert 'href="/p/sam/start"' in page  # still reachable from the sidebar

    r = client.post("/p/sam/start/restore", follow_redirects=False)
    assert r.headers["location"] == "/p/sam/start"
    assert yaml.safe_load(meta.read_text()) == {"display_name": "Sam"}
    assert "Setup 1 of 6" in client.get("/p/sam/").text


def test_dismiss_keeps_other_profile_keys(client: TestClient, prof: profiles.Profile) -> None:
    meta = prof.db_path.parent / "profile.yaml"
    meta.write_text(yaml.safe_dump({"display_name": "Sam", "active_resume": "main"}))
    client.post("/p/sam/start/dismiss")
    stored = yaml.safe_load(meta.read_text())
    assert stored["active_resume"] == "main" and stored["getting_started_dismissed"] is True


def test_guided_page_shows_the_step_banner(client: TestClient) -> None:
    page = client.get("/p/sam/settings?from=start").text
    assert "Step 3 of 6: Say what you want and where." in page
    assert '<input type="hidden" name="next" value="start">' in page
    assert "Step 3 of 6" not in client.get("/p/sam/settings").text


def test_saving_preferences_with_next_start_returns_to_the_checklist(
    client: TestClient,
) -> None:
    form = {"titles": "MRI Technologist", "remote_ok": "on", "comp_floor_usd": "0"}
    r = client.post(
        "/p/sam/settings/prefs/form", data={**form, "next": "start"}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/p/sam/start"


def test_next_outside_the_allowlist_is_ignored(client: TestClient) -> None:
    form = {"titles": "MRI Technologist", "remote_ok": "on", "comp_floor_usd": "0"}
    r = client.post(
        "/p/sam/settings/prefs/form",
        data={**form, "next": "https://evil.example"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/p/sam/settings?saved=1"


def test_saving_the_resume_with_next_start_returns_to_the_checklist(
    client: TestClient, prof: profiles.Profile
) -> None:
    r = client.post("/p/sam/resume", data={"text": RESUME, "next": "start"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/p/sam/start"
    assert prof.resume_path.read_text() == RESUME


def test_saving_sources_with_next_start_returns_to_the_checklist(client: TestClient) -> None:
    r = client.post(
        "/p/sam/sources", data={"on.hn_who_hiring": "on", "next": "start"}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "/p/sam/start"


def _ai_step(page: str) -> str:
    start = page.rindex("<li", 0, page.index("Connect AI (optional)"))
    return page[start : page.index("</li>", start)]


def test_missing_shared_config_keeps_the_ai_step_neutral(client: TestClient) -> None:
    step = _ai_step(client.get("/p/sam/start").text)
    assert 'class="step is-todo"' in step
    assert "is-attention" not in step
    assert "This step is for whoever set up Shortlist." in step
    assert 'class="btn btn-quiet"' in step  # not dressed as the person's next move


def test_unreadable_shared_config_marks_the_ai_step(client: TestClient) -> None:
    cfg = paths.config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("anthropic: [broken")
    step = _ai_step(client.get("/p/sam/start").text)
    assert 'class="step is-attention"' in step
    assert "can&#39;t be read" in step
