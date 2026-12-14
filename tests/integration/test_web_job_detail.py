"""Job detail: status select, tailoring button and progress, materials and files."""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import paths, profiles
from shortlist.config import DEFAULT_CONFIG_YAML
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist_web.app import create_app

KEY = "SHORTLIST_TEST_KEY"


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv(KEY, raising=False)
    prof = profiles.create("sam", "Sam")
    prof.resume_path.parent.mkdir(parents=True, exist_ok=True)
    prof.resume_path.write_text("# Sam\n\nPACS administrator.\n")
    return prof


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


@pytest.fixture
def jid(prof: profiles.Profile) -> int:
    job = store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="workday",
            external_id="1",
            company="Wellstar Health",
            title="PACS Administrator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
        ),
    )
    return job.id


def _connect_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = paths.config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(DEFAULT_CONFIG_YAML.replace("ANTHROPIC_API_KEY", KEY))
    monkeypatch.setenv(KEY, "sk-test")


def _tailored(prof: profiles.Profile, jid: int, tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    (out / "resume.md").write_text("Tailored resume text")
    (out / "cover.md").write_text("Dear team")
    (out / "resume.pdf").write_bytes(b"%PDF-1.4 fake")
    with sqlite3.connect(prof.db_path) as conn:
        conn.execute(
            "INSERT INTO tailor_outputs (job_id, output_dir, rendered_at) VALUES (?, ?, ?)",
            (jid, str(out), "2026-12-14T10:00:00+00:00"),
        )
    return out


def test_status_select_has_a_neutral_placeholder(client: TestClient, jid: int) -> None:
    page = client.get(f"/p/sam/job/{jid}").text
    start = page.index('<select id="status-select"')
    select = page[start : page.index("</select>", start)]
    options = re.findall(r"<option[^>]*>[^<]*</option>", select)
    assert options[0] == '<option value="" selected disabled>Move to…</option>'
    assert sum("selected" in o for o in options) == 1
    assert 'Status now: <span class="badge status-new">New</span>' in page
    assert 'aria-describedby="status-now"' in select


def test_saving_without_picking_a_status_explains(client: TestClient, jid: int) -> None:
    r = client.post(f"/p/sam/track/{jid}", data={"status": ""})
    assert r.status_code == 400
    assert "Pick a status to move to." in r.text
    assert 'aria-invalid="true"' in r.text


def test_tailor_button_is_disabled_with_a_reason_without_ai(client: TestClient, jid: int) -> None:
    page = client.get(f"/p/sam/job/{jid}").text
    assert re.search(r"<button[^>]*\sdisabled[\s>][^>]*>?Tailor resume</button>", page)
    assert "AI isn&#39;t connected yet. Whoever set up Shortlist can connect it." in page


def test_tailor_button_works_with_ai_connected(
    client: TestClient, jid: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect_ai(monkeypatch)
    page = client.get(f"/p/sam/job/{jid}").text
    assert f'hx-post="/p/sam/tailor/{jid}"' in page
    assert not re.search(r"<button[^>]*\sdisabled[\s>][^>]*>?Tailor resume</button>", page)


def test_materials_poll_while_this_job_is_tailoring(
    client: TestClient, prof: profiles.Profile, jid: int
) -> None:
    run_id = runs.start(prof.db_path, "tailor")
    runs.log(prof.db_path, run_id, f"tailor: job {jid}")
    part = client.get(f"/p/sam/job/{jid}/materials").text
    assert "every 3s" in part
    assert "Writing a resume and cover letter for Wellstar Health" in part

    runs.finish(prof.db_path, run_id, "error", "RateLimitError")
    part = client.get(f"/p/sam/job/{jid}/materials").text
    assert "every 3s" not in part
    assert "The last try didn't finish: RateLimitError" in part


def test_another_jobs_tailoring_does_not_show_here(
    client: TestClient, prof: profiles.Profile, jid: int
) -> None:
    run_id = runs.start(prof.db_path, "tailor")
    runs.log(prof.db_path, run_id, "tailor: job 999")
    assert "every 3s" not in client.get(f"/p/sam/job/{jid}/materials").text


def test_materials_have_copy_buttons_and_downloads(
    client: TestClient, prof: profiles.Profile, jid: int, tmp_path: Path
) -> None:
    _tailored(prof, jid, tmp_path)
    page = client.get(f"/p/sam/job/{jid}").text
    assert 'data-copy="m-resume-text"' in page
    assert 'data-copy="m-cover-text"' in page
    assert f'href="/p/sam/job/{jid}/file/resume.pdf"' in page
    assert "file/cover.pdf" not in page  # only files that exist are offered


def test_file_route_serves_only_allowlisted_names(
    client: TestClient, prof: profiles.Profile, jid: int, tmp_path: Path
) -> None:
    out = _tailored(prof, jid, tmp_path)
    (out / "secret.txt").write_text("nope")
    r = client.get(f"/p/sam/job/{jid}/file/resume.pdf")
    assert r.status_code == 200
    assert r.content == b"%PDF-1.4 fake"
    assert "wellstar-health-resume.pdf" in r.headers["content-disposition"]
    assert client.get(f"/p/sam/job/{jid}/file/secret.txt").status_code == 404
    assert client.get(f"/p/sam/job/{jid}/file/..%2Fsecret.txt").status_code == 404
    assert client.get(f"/p/sam/job/{jid}/file/cover.pdf").status_code == 404


def test_file_route_404s_for_an_untailored_job(client: TestClient, jid: int) -> None:
    assert client.get(f"/p/sam/job/{jid}/file/resume.pdf").status_code == 404


def test_back_link_keeps_the_filters_the_person_came_from(client: TestClient, jid: int) -> None:
    ref = {"referer": "http://testserver/p/sam/?q=pacs&show_unfit=true"}
    page = client.get(f"/p/sam/job/{jid}", headers=ref).text
    assert 'href="/p/sam/?q=pacs&amp;show_unfit=true">Back to jobs' in page
    other = {"referer": "https://evil.example/p/sam/?q=x"}
    assert 'href="/p/sam/">Back to jobs' in client.get(f"/p/sam/job/{jid}", headers=other).text
