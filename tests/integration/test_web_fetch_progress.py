"""The Jobs page shows a progress bar per source while a job search runs."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.store import progress, runs
from shortlist.store.progress import SourceProgress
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


def _searching(prof: profiles.Profile) -> int:
    """A fetch under way: Workday part done, Greenhouse finished, RSS waiting,
    Jooble paused, Indeed failed, Remotive running with no total yet."""
    db = prof.db_path
    run_id = runs.start(db, "fetch")
    runs.log(db, run_id, "fetch: 6 sources configured")
    names = ["workday", "greenhouse", "rss", "jooble", "indeed", "remotive"]
    progress.queue(db, run_id, names)
    rows = [
        SourceProgress("workday", 0, "running", 14, 84, "Wellstar, search 2 of 7", 23),
        SourceProgress("greenhouse", 1, "done", 3, 3, "", 4),
        SourceProgress("jooble", 3, "skipped", label="Skipped: paused until 3:10 PM"),
        SourceProgress("indeed", 4, "failed", label="Timed out <script>"),
        SourceProgress("remotive", 5, "running"),
    ]
    for row in rows:
        progress.save(db, run_id, row)
    return run_id


def _progress_tags(html: str) -> list[str]:
    return re.findall(r"<progress[^>]*>", html)


def test_jobs_page_shows_a_bar_per_source_while_searching(
    client: TestClient, sam: profiles.Profile
) -> None:
    _searching(sam)
    html = client.get("/p/sam/").text

    assert 'aria-label="Progress by source"' in html
    assert "Finding new jobs for Sam. 3 of 6 sources done." in html  # from the rows
    tags = _progress_tags(html)
    # workday, greenhouse, rss (queued), remotive (indeterminate); none for skipped or failed.
    assert len([t for t in tags if "setup" not in t and "aria-labelledby" not in t]) == 4
    assert (
        '<progress value="14" max="84" aria-label="Workday career sites, 14 of 84 searches">'
        in html
    )
    assert '<progress value="3" max="3" aria-label="Greenhouse, 3 of 3 companies">' in html
    assert '<progress value="0" max="1" aria-label="RSS feeds, waiting">' in html
    assert '<progress aria-label="Remotive, working">' in html  # no total: indeterminate
    assert "Wellstar, search 2 of 7" in html
    assert "+23 jobs" in html
    assert "Done, 3 of 3 companies" in html
    assert "Skipped: paused until 3:10 PM" in html
    assert "Timed out &lt;script&gt;" in html  # escaped
    assert "Timed out <script>" not in html


def test_panel_poll_keeps_the_bars_and_the_controls(
    client: TestClient, sam: profiles.Profile
) -> None:
    run_id = _searching(sam)
    html = client.get("/p/sam/activity?sources=1&details_open=1").text

    assert "every 2s" in html
    assert "sources: 1" in html  # asks for bars again on the next poll
    assert "details_open" in html
    assert f'hx-post="/p/sam/runs/{run_id}/stop"' in html
    assert 'aria-label="Workday career sites, 14 of 84 searches"' in html
    assert 'aria-live="off"' in html  # re-rendered bars are not read out each poll


def test_stop_keeps_the_bars(client: TestClient, sam: profiles.Profile) -> None:
    run_id = _searching(sam)
    html = client.post(f"/p/sam/runs/{run_id}/stop", data={"sources": "1"}).text
    assert "Stopping" in html
    assert 'aria-label="Progress by source"' in html


def test_other_pages_keep_the_compact_panel(client: TestClient, sam: profiles.Profile) -> None:
    _searching(sam)
    for page in ("/p/sam/logs", "/p/sam/settings"):
        html = client.get(page).text
        assert "Finding new jobs" in html
        assert "Progress by source" not in html
    assert "Progress by source" not in client.get("/p/sam/activity").text


def test_final_states_show_once_the_search_ends_then_go_on_reload(
    client: TestClient, sam: profiles.Profile
) -> None:
    run_id = _searching(sam)
    progress.save(sam.db_path, run_id, SourceProgress("workday", 0, "done", 84, 84, "", 31))
    runs.finish(sam.db_path, run_id, "ok", "fetched 35 jobs")

    ended = client.get("/p/sam/activity?was_running=1&sources=1")
    assert ended.headers.get("HX-Trigger") == "run-finished"
    assert "every 2s" not in ended.text
    assert "Done, 84 of 84 searches" in ended.text
    assert "+31 jobs" in ended.text

    assert "Progress by source" not in client.get("/p/sam/").text


def test_idle_jobs_page_has_no_bars(client: TestClient, sam: profiles.Profile) -> None:
    html = client.get("/p/sam/").text
    assert "Progress by source" not in html
    assert "sources: 1" in html  # so the panel asks for bars once a search starts


def test_a_run_without_progress_rows_shows_no_list(
    client: TestClient, sam: profiles.Profile
) -> None:
    run_id = runs.start(sam.db_path, "fetch")
    runs.log(sam.db_path, run_id, "fetch: 2 sources configured")
    html = client.get("/p/sam/").text
    assert "Finding new jobs" in html
    assert "Progress by source" not in html
