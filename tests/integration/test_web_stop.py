"""The Stop button: on the activity panel and the Logs page, only while a run
is going, and a POST that asks the run to stop."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.store import runs
from shortlist_web.app import create_app


@pytest.fixture
def sam(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    return profiles.create("sam", "Sam")


@pytest.fixture
def client(sam: profiles.Profile) -> TestClient:
    return TestClient(create_app())


def _fetching(prof: profiles.Profile) -> int:
    run_id = runs.start(prof.db_path, "fetch")
    runs.log(prof.db_path, run_id, "fetch: 3 sources configured")
    return run_id


# --- activity panel -----------------------------------------------------------


def test_panel_shows_stop_only_while_a_run_is_going(
    client: TestClient, sam: profiles.Profile
) -> None:
    assert "/stop" not in client.get("/p/sam/activity").text

    run_id = _fetching(sam)
    busy = client.get("/p/sam/activity").text
    assert f'hx-post="/p/sam/runs/{run_id}/stop"' in busy
    assert 'hx-target="#activity"' in busy
    assert ">Stop<" in busy

    runs.finish(sam.db_path, run_id, "ok", "fetched 0 jobs")
    assert "/stop" not in client.get("/p/sam/activity?was_running=1").text


def test_stop_asks_the_run_to_stop_and_returns_the_panel(
    client: TestClient, sam: profiles.Profile
) -> None:
    run_id = _fetching(sam)
    r = client.post(f"/p/sam/runs/{run_id}/stop", data={"details_open": "1"})

    assert r.status_code == 200
    assert runs.cancel_requested(sam.db_path, run_id)
    assert 'id="activity"' in r.text
    assert "Stopping" in r.text
    assert "/stop" not in r.text  # no second Stop while it is stopping
    assert "every 2s" in r.text  # keeps polling until the run ends
    assert "<details" not in r.text or "open" in r.text


def test_panel_says_the_run_was_stopped(client: TestClient, sam: profiles.Profile) -> None:
    run_id = _fetching(sam)
    runs.request_cancel(sam.db_path, run_id)
    runs.finish(sam.db_path, run_id, "cancelled", "Searched 1 of 3 sources. 4 jobs saved.")

    done = client.get("/p/sam/activity?was_running=1")
    assert done.headers.get("HX-Trigger") == "run-finished"
    assert "Stopped finding new jobs. Searched 1 of 3 sources. 4 jobs saved." in done.text

    later = client.get("/p/sam/activity").text
    assert "Last job search: stopped today at" in later


def test_stop_an_unknown_run_is_404(client: TestClient, sam: profiles.Profile) -> None:
    r = client.post("/p/sam/runs/999/stop")
    assert r.status_code == 404
    assert r.headers["HX-Retarget"] == "#toast"


def test_stop_another_persons_run_is_404(client: TestClient, sam: profiles.Profile) -> None:
    alex = profiles.create("alex", "Alex")
    alex_run = _fetching(alex)
    # Sam's database has no run with that id.
    assert client.post(f"/p/sam/runs/{alex_run}/stop").status_code == 404
    assert not runs.cancel_requested(alex.db_path, alex_run)


def test_stop_a_finished_run_is_409(client: TestClient, sam: profiles.Profile) -> None:
    run_id = _fetching(sam)
    runs.finish(sam.db_path, run_id, "ok", "fetched 0 jobs")

    r = client.post(f"/p/sam/runs/{run_id}/stop")
    assert r.status_code == 409
    assert r.headers["HX-Retarget"] == "#toast"
    assert "already finished" in r.text


def test_stop_is_post_only(client: TestClient, sam: profiles.Profile) -> None:
    run_id = _fetching(sam)
    assert client.get(f"/p/sam/runs/{run_id}/stop").status_code == 405
    assert not runs.cancel_requested(sam.db_path, run_id)


def test_stop_from_another_site_is_refused(client: TestClient, sam: profiles.Profile) -> None:
    run_id = _fetching(sam)
    r = client.post(f"/p/sam/runs/{run_id}/stop", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert not runs.cancel_requested(sam.db_path, run_id)


# --- Logs page ----------------------------------------------------------------


def test_logs_page_has_stop_for_the_running_run_only(
    client: TestClient, sam: profiles.Profile
) -> None:
    old = runs.start(sam.db_path, "rank")
    runs.finish(sam.db_path, old, "ok", "cosine_scored=1")
    run_id = _fetching(sam)

    page = client.get("/p/sam/logs").text
    assert f'hx-post="/p/sam/runs/{run_id}/stop"' in page
    assert f"/p/sam/runs/{old}/stop" not in page
    assert '<span class="badge state-running">Running</span>' in page

    runs.request_cancel(sam.db_path, run_id)
    stopping = client.get("/p/sam/logs").text
    assert "/stop" not in stopping
    assert '<span class="badge state-running">Stopping</span>' in stopping


def test_logs_page_badges_stopped_and_interrupted_runs(
    client: TestClient, sam: profiles.Profile
) -> None:
    run_id = runs.start(sam.db_path, "fetch")
    runs.finish(sam.db_path, run_id, "cancelled", "Searched 1 of 3 sources. 4 jobs saved.")
    run_id = runs.start(sam.db_path, "rank")
    runs.finish(sam.db_path, run_id, "interrupted", None)

    page = client.get("/p/sam/logs").text
    assert '<span class="badge state-off">Stopped</span>' in page
    assert "Searched 1 of 3 sources. 4 jobs saved." in page
    assert '<span class="badge state-setup">Interrupted</span>' in page
