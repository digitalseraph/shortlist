"""Adding a job by hand: the form, what it saves, and how the job is treated after."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import MANUAL_SOURCE, Job, RawJob
from shortlist.store import db as store_db
from shortlist_web.app import create_app

FORM = {
    "title": "MR Clinical Education Specialist",
    "company": "Siemens Healthineers",
    "url": "https://example.com/jobs/mr-ces",
    "location": "Southeast",
    "description": "Train customers on MRI scanners. Pay: $95,000 - $115,000 per year.",
}


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("sam", "Sam")
    # Titles and places that the added job does not match.
    prefs = yaml.safe_load(prof.prefs_path.read_text())
    prefs |= {"titles": ["PACS Administrator"], "locations": ["Atlanta"], "remote_ok": False}
    prof.prefs_path.write_text(yaml.safe_dump(prefs))
    return prof


@pytest.fixture
def scoring_started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    # Scoring needs the embedding model; the tests only check it is started.
    started: list[str] = []
    monkeypatch.setattr(
        "shortlist_web.routes.add_job.score_new_jobs",
        lambda app, profile, prefs: started.append(profile.slug),
    )
    return started


@pytest.fixture
def client(prof: profiles.Profile, scoring_started: list[str]) -> TestClient:
    return TestClient(create_app())


def _jobs(prof: profiles.Profile) -> list[Job]:
    return store_db.list_jobs(prof.db_path)


def _store(prof: profiles.Profile, source: str, n: int) -> None:
    store_db.upsert_job(
        prof.db_path,
        RawJob(
            source=source,
            external_id=str(n),
            company="Acme",
            title=f"Job {n}",
            url=f"https://example.com/{n}",  # type: ignore[arg-type]
            posted_at=datetime.now(UTC),
        ),
    )


def test_form_page_renders(client: TestClient) -> None:
    r = client.get("/p/sam/jobs/new")
    assert r.status_code == 200
    assert "Add a job" in r.text
    for name in ("title", "company", "url", "location", "description"):
        assert f'name="{name}"' in r.text


def test_jobs_page_links_to_the_form(client: TestClient) -> None:
    assert 'href="/p/sam/jobs/new"' in client.get("/p/sam/").text


def test_saving_stores_the_job_and_opens_it(
    client: TestClient, prof: profiles.Profile, scoring_started: list[str]
) -> None:
    r = client.post("/p/sam/jobs/new", data=FORM, follow_redirects=False)
    assert r.status_code == 303
    [job] = _jobs(prof)
    assert r.headers["location"] == f"/p/sam/job/{job.id}"
    assert job.source == MANUAL_SOURCE
    assert job.title == FORM["title"]
    assert job.company == FORM["company"]
    assert job.location == "Southeast"
    assert job.description_md == FORM["description"]
    assert scoring_started == ["sam"]


def test_pay_is_read_from_the_description_when_left_empty(
    client: TestClient, prof: profiles.Profile
) -> None:
    client.post("/p/sam/jobs/new", data=FORM)
    [job] = _jobs(prof)
    assert (job.comp_min, job.comp_max) == (95_000, 115_000)


def test_pay_fields_win_and_accept_k(client: TestClient, prof: profiles.Profile) -> None:
    client.post("/p/sam/jobs/new", data=FORM | {"pay_min": "$90k", "pay_max": "120,000"})
    [job] = _jobs(prof)
    assert (job.comp_min, job.comp_max) == (90_000, 120_000)


def test_remote_checkbox(client: TestClient, prof: profiles.Profile) -> None:
    client.post("/p/sam/jobs/new", data=FORM | {"remote": "on"})
    assert _jobs(prof)[0].remote


def test_same_link_updates_instead_of_duplicating(
    client: TestClient, prof: profiles.Profile
) -> None:
    client.post("/p/sam/jobs/new", data=FORM)
    client.post("/p/sam/jobs/new", data=FORM | {"title": "MR Applications Specialist"})
    [job] = _jobs(prof)
    assert job.title == "MR Applications Specialist"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"title": " "}, "Enter the job title"),
        ({"company": ""}, "Enter the company"),
        ({"url": ""}, "Enter the link to the posting"),
        ({"url": "not a link"}, "full web address"),
        ({"pay_min": "lots"}, "Pay must be a number"),
        ({"pay_min": "120000", "pay_max": "90000"}, "lowest pay is higher"),
    ],
)
def test_mistakes_are_shown_and_nothing_is_saved(
    client: TestClient, prof: profiles.Profile, change: dict[str, str], message: str
) -> None:
    r = client.post("/p/sam/jobs/new", data=FORM | change)
    assert r.status_code == 400
    assert message in r.text
    # What was typed is kept, so nothing has to be entered again.
    assert "Train customers on MRI scanners." in r.text
    assert _jobs(prof) == []


def test_added_job_shows_even_when_it_misses_preferences(client: TestClient) -> None:
    client.post("/p/sam/jobs/new", data=FORM)
    page = client.get("/p/sam/?per_page=1000").text
    assert FORM["title"] in page


def test_found_on_filter_names_added_jobs(client: TestClient, prof: profiles.Profile) -> None:
    # The filter appears once jobs come from more than one source.
    _store(prof, "greenhouse", 7)
    client.post("/p/sam/jobs/new", data=FORM)
    page = client.get("/p/sam/").text
    assert "Added by you" in page
    filtered = client.get(f"/p/sam/?source={MANUAL_SOURCE}").text
    assert FORM["title"] in filtered


def test_cleanup_keeps_jobs_you_added(prof: profiles.Profile) -> None:
    _store(prof, MANUAL_SOURCE, 1)
    _store(prof, "greenhouse", 2)
    assert store_db.purge_untailored(prof.db_path) == 1
    assert [j.source for j in _jobs(prof)] == [MANUAL_SOURCE]


def test_cleanup_keeps_applications_that_were_never_tailored(prof: profiles.Profile) -> None:
    # Applying with the usual resume skips tailoring; the cleanup promises
    # applications stay, so a job anyone has acted on is kept.
    _store(prof, "greenhouse", 1)
    _store(prof, "greenhouse", 2)
    applied = next(j for j in _jobs(prof) if j.external_id == "1")
    store_db.transition_status(prof.db_path, applied.id, "applied")
    assert store_db.purge_untailored(prof.db_path) == 1
    assert [j.external_id for j in _jobs(prof)] == ["1"]
