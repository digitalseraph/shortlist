"""Jobs list pages: every filter and sort runs over all jobs, then one page is shown."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist_web.app import create_app

JOBS = 60


def _add(prof: profiles.Profile, n: int, **extra: object) -> int:
    fields: dict[str, object] = {
        "source": "greenhouse",
        "external_id": str(n),
        "company": f"Acme {n:02d}",
        "title": f"Engineer {n:02d}",
        "url": f"https://example.com/{n}",
        "posted_at": datetime.now(UTC) - timedelta(days=1),
        "remote": True,
        "location": "Remote",
    }
    fields.update(extra)
    job = store_db.upsert_job(prof.db_path, RawJob.model_validate(fields))
    assert job.id is not None
    return job.id


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("sam", "Sam")
    prof.prefs_path.write_text(
        yaml.safe_dump(
            {
                "titles": ["Engineer"],
                "locations": ["Atlanta"],
                "remote_ok": True,
                "seniority": [],
                "comp_floor_usd": 0,
                "exclude_keywords": [],
            }
        )
    )
    for n in range(JOBS):
        job_id = _add(prof, n)
        # Scores 40..99: the highest-scored job is #59, the lowest #00.
        store_db.update_score(prof.db_path, job_id, score=40 + n, reason="", model="cosine_only")
    return prof


@pytest.fixture
def client(prof: profiles.Profile) -> TestClient:
    return TestClient(create_app())


def _titles(page: str) -> list[str]:
    return re.findall(r'class="job-title"[^>]*>([^<]+)<', page)


def _get(client: TestClient, query: str = "") -> str:
    r = client.get(f"/p/sam/?max_age_days=0&{query}")
    assert r.status_code == 200
    return r.text


def test_shows_fifty_jobs_a_page_by_default(client: TestClient) -> None:
    page = _get(client)
    assert len(_titles(page)) == 50
    assert "Showing 1–50 of 60 jobs" in page


def test_second_page_holds_the_rest(client: TestClient) -> None:
    page = _get(client, "page=2")
    assert len(_titles(page)) == 10
    assert "Showing 51–60 of 60 jobs" in page


@pytest.mark.parametrize("size", [25, 50, 100, 200, 500, 1000])
def test_page_size_can_be_chosen(client: TestClient, size: int) -> None:
    page = _get(client, f"per_page={size}")
    assert len(_titles(page)) == min(size, JOBS)
    assert re.search(rf'<option value="{size}" selected>', page)


def test_an_unknown_page_size_falls_back_to_fifty(client: TestClient) -> None:
    assert len(_titles(_get(client, "per_page=7"))) == 50


def test_a_page_past_the_end_shows_the_last_page(client: TestClient) -> None:
    assert len(_titles(_get(client, "page=99"))) == 10


def test_sorting_covers_every_job_not_just_the_page(client: TestClient) -> None:
    """Lowest match first: page 1 starts with the lowest of all 60, not of the shown 50."""
    titles = _titles(_get(client, "sort=score&dir=asc&per_page=25"))
    assert titles[0] == "Engineer 00"
    assert _titles(_get(client, "sort=score&dir=desc&per_page=25"))[0] == "Engineer 59"
    assert _titles(_get(client, "sort=score&dir=asc&per_page=25&page=3"))[-1] == "Engineer 59"


def test_page_links_keep_the_filters_and_sort(client: TestClient) -> None:
    page = _get(client, "sort=title&dir=asc&per_page=25&q=engineer")
    link = re.search(r'href="([^"]*&amp;page=2)"', page)
    assert link is not None
    href = link.group(1).replace("&amp;", "&")
    for part in ("sort=title", "dir=asc", "per_page=25", "q=engineer"):
        assert part in href


def test_jobs_without_pay_sort_last_either_way(client: TestClient, prof: profiles.Profile) -> None:
    _add(prof, 100, title="Engineer paid", comp_min=150000, comp_max=200000)
    for direction in ("asc", "desc"):
        titles = _titles(_get(client, f"sort=comp&dir={direction}&per_page=1000"))
        assert titles[0] == "Engineer paid", direction


def test_status_filter(client: TestClient, prof: profiles.Profile) -> None:
    store_db.transition_status(prof.db_path, 1, "tailored")
    page = _get(client, "status=tailored")
    assert _titles(page) == ["Engineer 00"]
    assert "Status: Tailored" in page  # an active-filter chip


def test_pay_filters(client: TestClient, prof: profiles.Profile) -> None:
    _add(prof, 100, title="Engineer well paid", comp_min=180000, comp_max=220000)
    _add(prof, 101, title="Engineer low paid", comp_min=50000, comp_max=60000)
    assert set(_titles(_get(client, "has_pay=true"))) == {"Engineer well paid", "Engineer low paid"}
    assert _titles(_get(client, "has_pay=true&min_pay=150000")) == ["Engineer well paid"]


def test_source_filter(client: TestClient, prof: profiles.Profile) -> None:
    _add(prof, 100, source="lever", title="Engineer from Lever")
    page = _get(client, "source=lever")
    assert _titles(page) == ["Engineer from Lever"]
    assert '<option value="lever" selected>Lever' in page


def test_hide_jobs_that_mention_travel(client: TestClient, prof: profiles.Profile) -> None:
    _add(prof, 100, title="Engineer road warrior", description_md="Travel up to 50% of the time.")
    assert "Engineer road warrior" in _titles(_get(client, "per_page=1000"))
    assert "Engineer road warrior" not in _titles(_get(client, "per_page=1000&hide=travel"))


def test_search_matches_location(client: TestClient, prof: profiles.Profile) -> None:
    _add(prof, 100, title="Engineer in town", location="Atlanta, GA", remote=False)
    assert _titles(_get(client, "q=atlanta")) == ["Engineer in town"]


def test_search_matches_description(client: TestClient, prof: profiles.Profile) -> None:
    _add(prof, 100, title="Engineer quiet", description_md="Train customers on MAGNETOM scanners.")
    assert _titles(_get(client, "q=magnetom")) == ["Engineer quiet"]


def test_active_filter_chips_remove_one_filter(client: TestClient) -> None:
    page = _get(client, "q=engineer&remote_only=true")
    chip = re.search(r'<a class="chip-remove" href="([^"]+)"[^>]*>\s*Search: engineer', page)
    assert chip is not None
    href = chip.group(1).replace("&amp;", "&")
    assert "q=" not in href
    assert "remote_only=true" in href


def test_htmx_table_swap_is_paged_too(client: TestClient) -> None:
    r = client.get("/p/sam/?max_age_days=0&per_page=25", headers={"HX-Request": "true"})
    assert len(_titles(r.text)) == 25


def test_page_links_do_not_inherit_the_old_page(client: TestClient) -> None:
    """htmx inherits hx-include: without hx-disinherit, a page link would also
    send the wrapper's hidden page and sort fields, and the old page would win."""
    page = _get(client, "per_page=25&page=2")
    assert re.search(r'<div id="joblist-wrap" hx-disinherit="\*"', page)


def _legend(page: str) -> str:
    found = re.search(r'<details class="legend-panel"[^>]*>(.*?)</details>', page, re.S)
    assert found is not None
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", found.group(1)))


def test_legend_is_labelled_and_covers_every_kind_of_mark(client: TestClient) -> None:
    text = _legend(_get(client))
    assert "What the marks mean" in text
    for group in ("Match score", "Labels on a job", "Status", "Filters"):
        assert group in text, group
    assert "Strong match" in text and "75" in text
    assert "Not scored" in text
    assert "Worth checking before you apply" in text and "Good to know" in text
    assert "Phone screen" in text and "Offer" in text
    assert "Greyed out" not in text  # only while hidden jobs are shown
    assert "Greyed out" in _legend(_get(client, "show_unfit=true"))


def test_caution_and_info_labels_look_different(client: TestClient, prof: profiles.Profile) -> None:
    """Not by colour alone: each kind has its own icon."""
    _add(prof, 100, title="Engineer A", description_md="Travel up to 25%. Hybrid role.")
    page = _get(client, "q=Engineer A")
    caution = re.search(r'<span class="flag flag-caution">(.*?)</span>', page, re.S)
    info = re.search(r'<span class="flag flag-info">(.*?)</span>', page, re.S)
    assert caution is not None and "Travel 25%" in caution.group(1)
    assert info is not None and "Hybrid" in info.group(1)
    assert "icon-circle-alert" in caution.group(1)
    assert "icon-info" in info.group(1)


def test_legend_starts_collapsed(client: TestClient) -> None:
    tag = re.search(r'<details class="legend-panel"[^>]*>', _get(client))
    assert tag is not None
    assert " open" not in tag.group(0)
