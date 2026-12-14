"""Applications: a keyboard "Move to" form next to drag and drop."""

from __future__ import annotations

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


def _job(prof: profiles.Profile, status: str) -> int:
    job = store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="workday",
            external_id="1",
            company="Wellstar",
            title="PACS Administrator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
        ),
    )
    for step in ("tailored", "applied")[: ("tailored", "applied").index(status) + 1]:
        store_db.transition_status(prof.db_path, job.id, step)  # type: ignore[arg-type]
    return job.id


def _status(prof: profiles.Profile, jid: int) -> str:
    return next(j.status for j in store_db.list_jobs(prof.db_path) if j.id == jid)


def test_each_card_has_a_labelled_move_to_form(client: TestClient, prof: profiles.Profile) -> None:
    jid = _job(prof, "applied")
    page = client.get("/p/sam/applications").text
    assert f'action="/p/sam/applications/move/{jid}"' in page
    assert (
        f'<label class="visually-hidden" for="move-{jid}">Move PACS Administrator to</label>'
        in page
    )
    # Only the moves the state machine allows, in pipeline order.
    form = page[page.index(f'id="move-{jid}"') :]
    form = form[: form.index("</select>")]
    assert form.index('value="screen"') < form.index('value="rejected"')
    assert 'value="offer"' not in form
    assert "Drag it, or use Move to." in page


def test_plain_form_moves_and_returns_to_the_board(
    client: TestClient, prof: profiles.Profile
) -> None:
    jid = _job(prof, "applied")
    r = client.post(
        f"/p/sam/applications/move/{jid}",
        data={"status": "screen", "back": "1"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/p/sam/applications"
    assert _status(prof, jid) == "screen"


def test_plain_form_refusal_re_renders_the_board_with_the_error(
    client: TestClient, prof: profiles.Profile
) -> None:
    jid = _job(prof, "applied")
    r = client.post(f"/p/sam/applications/move/{jid}", data={"status": "offer", "back": "1"})
    assert r.status_code == 400
    assert 'class="error" role="alert"' in r.text
    assert "<h1>Applications</h1>" in r.text
    assert _status(prof, jid) == "applied"


def test_move_without_a_choice_is_refused(client: TestClient, prof: profiles.Profile) -> None:
    jid = _job(prof, "applied")
    r = client.post(f"/p/sam/applications/move/{jid}", data={"status": ""})
    assert r.status_code == 400
    assert "Pick a column" in r.text


def test_scripted_move_gets_a_toast(client: TestClient, prof: profiles.Profile) -> None:
    jid = _job(prof, "tailored")
    r = client.post(f"/p/sam/applications/move/{jid}", data={"status": "applied"})
    assert r.status_code == 200
    assert "Moved to Applied." in r.text
