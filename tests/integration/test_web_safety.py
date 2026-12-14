"""Phase 0 safety and correctness: local HTMX, live regions, run and fetch
guards, and inline errors for plain (non-HTMX) forms."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.profiles import Profile
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist.tailor.pdf import PandocMissingError
from shortlist_web.app import create_app

CONFIG_YAML = """\
anthropic:
  key_source: env
  key_env_var: ANTHROPIC_API_KEY
budget:
  daily_usd: 0
  monthly_usd: 0
paths: {}
ranker:
  top_k_for_llm_rerank: 30
  embedding_model: bge-small-en-v1.5
  rerank_model: claude-haiku-4-5-20251001
tailor:
  model: claude-sonnet-4-6
  cover_paragraphs: 3
"""


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    return tmp_path


@pytest.fixture
def client(env: Path) -> TestClient:
    return TestClient(create_app())


def _with_source(prof: Profile) -> Profile:
    """Switch on one source (HN) so Fetch has something to run."""
    text = prof.prefs_path.read_text().replace("hn_enabled: false", "hn_enabled: true")
    prof.prefs_path.write_text(text)
    return prof


def _ready_for_ai(env: Path, prof: Profile, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = env / "config" / "config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(CONFIG_YAML)
    prof.resume_path.parent.mkdir(parents=True, exist_ok=True)
    prof.resume_path.write_text("# Resume\n")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")


def _seed_job(db: Path) -> int:
    raw = RawJob(
        source="greenhouse",
        external_id="gh_1",
        company="Acme",
        title="MRI Technologist",
        url="https://example.com/1",
        posted_at=datetime.now(UTC),
    )
    return store_db.upsert_job(db, raw).id


# --- HTMX and accessibility ------------------------------------------------


def test_htmx_is_served_locally_not_from_a_cdn(client: TestClient) -> None:
    profiles.create("david", "David")
    js = client.get("/static/htmx.min.js")
    assert js.status_code == 200
    assert 'version:"2.0.4"' in js.text
    page = client.get("/p/david/").text
    assert "unpkg.com" not in page
    assert '<script src="/static/htmx.min.js"></script>' in page


def test_toast_is_a_live_region_and_switcher_has_a_label(client: TestClient) -> None:
    profiles.create("david", "David")
    page = client.get("/p/david/").text
    assert (
        '<div id="toast" class="toast-region" role="status" aria-live="polite" '
        'aria-atomic="true">' in page
    )
    assert '<label for="person-switcher">Person</label>' in page
    assert '<select id="person-switcher"' in page


def test_error_toast_is_announced_as_an_alert(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.post("/p/david/rank/selected")
    assert r.status_code == 400
    assert 'role="alert"' in r.text


# --- fetch guard ------------------------------------------------------------


def test_fetch_with_broken_prefs_is_a_400_toast_not_a_500(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    prof.prefs_path.write_text("titles: [unclosed\n")
    r = client.post("/p/david/fetch")
    assert r.status_code == 400
    assert "preferences" in r.text
    assert 'href="/p/david/settings"' in r.text


def test_fetch_with_no_source_switched_on_says_so(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.post("/p/david/fetch")
    assert r.status_code == 400
    assert "No job sources are switched on" in r.text
    assert 'href="/p/david/sources"' in r.text


# --- run guard --------------------------------------------------------------


def test_second_fetch_while_one_is_running_is_409(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = _with_source(profiles.create("david", "David"))
    called: list[Path] = []
    monkeypatch.setattr(
        "shortlist_web.routes.actions.fetch_all",
        lambda db, prefs, **_kw: called.append(db) or "fetched 0 jobs",
    )
    runs.start(prof.db_path, "fetch")
    r = client.post("/p/david/fetch")
    assert r.status_code == 409
    assert "already running" in r.text
    assert called == []


def test_a_running_fetch_for_someone_else_does_not_block(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_source(profiles.create("david", "David"))
    alex = profiles.create("alex", "Alex")
    monkeypatch.setattr(
        "shortlist_web.routes.actions.fetch_all", lambda db, prefs, **_kw: "fetched 0 jobs"
    )
    runs.start(alex.db_path, "fetch")
    assert client.post("/p/david/fetch").status_code == 200


def test_second_tailor_while_one_is_running_is_409(
    client: TestClient, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = profiles.create("david", "David")
    _ready_for_ai(env, prof, monkeypatch)
    jid = _seed_job(prof.db_path)
    runs.start(prof.db_path, "tailor")
    r = client.post(f"/p/david/tailor/{jid}")
    assert r.status_code == 409
    assert "Tailoring is already running" in r.text


def test_run_buttons_disable_themselves_while_in_flight(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    _seed_job(prof.db_path)
    page = client.get("/p/david/?show_unfit=true").text
    assert page.count('hx-disabled-elt="this"') >= 4  # fetch, rank, rerank, tailor


# --- inline errors on plain forms -------------------------------------------


def test_duplicate_person_re_renders_the_form_with_the_error(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.post(
        "/profiles", data={"slug": "david", "display_name": "Dave", "titles": "Teacher"}
    )
    assert r.status_code == 400
    assert 'name="display_name"' in r.text
    assert 'value="Dave"' in r.text
    assert 'class="error-text"' in r.text
    assert "already exists" in r.text


def test_blank_person_name_re_renders_the_form(client: TestClient) -> None:
    r = client.post("/profiles", data={"slug": "x", "display_name": "   "})
    assert r.status_code == 400
    assert 'name="slug"' in r.text
    assert "cannot be blank" in r.text


def test_wrong_delete_confirmation_re_renders_the_people_page(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.post("/profiles/david/delete", data={"confirm": "nope"})
    assert r.status_code == 400
    assert "<h1>People</h1>" in r.text
    assert "type the display name exactly" in r.text


def test_unsupported_upload_re_renders_the_resume_page(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.post(
        "/p/david/resume/upload", files={"file": ("resume.exe", b"MZ", "application/x")}
    )
    assert r.status_code == 400
    assert '<textarea id="resume-text" name="text"' in r.text
    assert 'class="error"' in r.text


def test_export_failure_re_renders_the_resume_page(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = profiles.create("david", "David")
    prof.resume_path.parent.mkdir(parents=True, exist_ok=True)
    prof.resume_path.write_text("# Resume\n")

    def no_pandoc(*_a: object, **_kw: object) -> Path:
        raise PandocMissingError("pandoc is not installed")

    monkeypatch.setattr("shortlist_web.routes.resume.export_resume", no_pandoc)
    r = client.get("/p/david/resume/export.pdf")
    assert r.status_code == 503
    assert '<textarea id="resume-text" name="text"' in r.text
    assert "pandoc is not installed" in r.text


def test_disallowed_track_re_renders_the_job_page(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    jid = _seed_job(prof.db_path)
    r = client.post(f"/p/david/track/{jid}", data={"status": "offer"})
    assert r.status_code == 400
    assert "MRI Technologist" in r.text
    assert 'class="error"' in r.text
