import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from tenacity import wait_none

from shortlist.sources._ratelimit import RateLimitHit, clock
from shortlist.sources.ats.workday import WorkdayClient, WorkdaySource

FIXTURES = Path(__file__).parent.parent / "fixtures" / "workday"
WELLSTAR = "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers"
API = "https://wellstar.wd1.myworkdayjobs.com/wday/cxs/wellstar/wellstarcareers"
DETAIL_IDS = ["JR-82078", "JR-79547", "JR-63692"]


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def _no_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the 5xx retry path fast; the retry count is unchanged."""
    monkeypatch.setattr(WorkdayClient._send.retry, "wait", wait_none())  # type: ignore[attr-defined]


def _mock_wellstar() -> respx.Route:
    """Two search pages plus one detail per posting; returns the search route."""
    search = respx.post(f"{API}/jobs").mock(
        side_effect=[
            httpx.Response(200, json=_load("search_page1.json")),
            httpx.Response(200, json=_load("search_page2.json")),
        ]
    )
    for posting in (
        _load("search_page1.json")["jobPostings"] + _load("search_page2.json")["jobPostings"]
    ):
        req = posting["bulletFields"][0]
        respx.get(f"{API}{posting['externalPath']}").mock(
            return_value=httpx.Response(200, json=_load(f"detail_{req}.json"))
        )
    return search


@respx.mock
def test_fetch_pages_through_search_and_maps_details() -> None:
    search = _mock_wellstar()

    src = WorkdaySource(["Wellstar Health | " + WELLSTAR], ["PACS administrator"], delay_s=0)
    out = list(src.fetch(since=None))

    assert [j.external_id for j in out] == [f"wellstar:{r}" for r in DETAIL_IDS]
    assert search.call_count == 2
    bodies = [json.loads(c.request.content) for c in search.calls]
    assert [b["offset"] for b in bodies] == [0, 2]
    assert bodies[0]["searchText"] == "PACS administrator"
    assert bodies[0]["limit"] == 20

    first = out[0]
    assert first.source == "workday"
    assert first.company == "Wellstar Health"
    assert first.title == "Sr Clinical Application Analyst - ClinDoc/Risk Management"
    assert str(first.url) == (
        "https://wellstar.wd1.myworkdayjobs.com/wellstarcareers/job/VIRTUAL-GA/"
        "Sr-Clinical-Application-Analyst---ClinDoc-Risk-Management_JR-82078"
    )
    assert first.location == "VIRTUAL-GA"
    assert first.remote is True  # "VIRTUAL-<state>" location
    assert first.posted_at == datetime(2026, 12, 11, tzinfo=UTC)
    assert first.description_md is not None
    assert "<p>" not in first.description_md
    assert "what's possible" in first.description_md

    director = out[1]
    assert (director.comp_min, director.comp_max) == (120_000, 160_000)
    assert "- PACS" in (director.description_md or "")

    beaker = out[2]
    assert beaker.remote is False
    assert beaker.location == "1800 Parkway Place"


@respx.mock
def test_fetch_dedupes_postings_across_queries() -> None:
    search = respx.post(f"{API}/jobs").mock(
        return_value=httpx.Response(200, json=_load("search_page2.json") | {"total": 1})
    )
    detail = respx.get(url__regex=rf"{API}/job/.*").mock(
        return_value=httpx.Response(200, json=_load("detail_JR-63692.json"))
    )

    src = WorkdaySource([WELLSTAR], ["epic", "beaker"], delay_s=0)
    out = list(src.fetch(since=None))

    assert len(out) == 1
    assert out[0].company == "Wellstar"
    assert search.call_count == 2
    assert detail.call_count == 1


@respx.mock
def test_fetch_stops_at_max_pages() -> None:
    page = _load("search_page1.json") | {"total": 500}
    search = respx.post(f"{API}/jobs").mock(return_value=httpx.Response(200, json=page))
    respx.get(url__regex=rf"{API}/job/.*").mock(
        return_value=httpx.Response(200, json=_load("detail_JR-82078.json"))
    )

    src = WorkdaySource([WELLSTAR], ["epic"], max_pages=1, delay_s=0)
    list(src.fetch(since=None))

    assert search.call_count == 1


@respx.mock
def test_fetch_skips_detail_only_for_postings_already_stored() -> None:
    """Old but never-fetched postings (e.g. after a 429) still get fetched."""
    _mock_wellstar()
    page1 = _load("search_page1.json")["jobPostings"]
    stored = f"https://wellstar.wd1.myworkdayjobs.com/wellstarcareers{page1[1]['externalPath']}"

    src = WorkdaySource([WELLSTAR], ["epic"], delay_s=0)
    src.remember({stored})
    # A `since` after every posting must not hide postings that were never stored.
    out = list(src.fetch(since=datetime.now(UTC) - timedelta(minutes=5)))

    assert [j.external_id for j in out] == ["wellstar:JR-82078", "wellstar:JR-63692"]
    get_calls = [c for c in respx.calls if c.request.method == "GET"]
    assert len(get_calls) == 2


@respx.mock
def test_server_error_on_one_site_does_not_stop_the_next(
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = respx.post(
        "https://choa.wd12.myworkdayjobs.com/wday/cxs/choa/externalcareers/jobs"
    ).mock(return_value=httpx.Response(500))
    _mock_wellstar()

    src = WorkdaySource(
        ["https://choa.wd12.myworkdayjobs.com/externalcareers", WELLSTAR],
        ["PACS administrator"],
        delay_s=0,
    )
    with caplog.at_level(logging.WARNING, logger="shortlist.sources.ats.workday"):
        out = list(src.fetch(since=None))

    assert broken.call_count == 4  # retried, then given up
    assert len(out) == 3
    assert any("choa.wd12.myworkdayjobs.com" in r.getMessage() for r in caplog.records)


@respx.mock
def test_failed_detail_skips_only_that_posting() -> None:
    respx.post(f"{API}/jobs").mock(
        side_effect=[
            httpx.Response(200, json=_load("search_page1.json")),
            httpx.Response(200, json=_load("search_page2.json")),
        ]
    )
    respx.get(url__regex=rf"{API}/job/.*_JR-82078$").mock(return_value=httpx.Response(404))
    respx.get(url__regex=rf"{API}/job/.*_JR-79547$").mock(
        return_value=httpx.Response(200, json=_load("detail_JR-79547.json"))
    )
    respx.get(url__regex=rf"{API}/job/.*_JR-63692$").mock(
        return_value=httpx.Response(200, json=_load("detail_JR-63692.json"))
    )

    out = list(WorkdaySource([WELLSTAR], ["epic"], delay_s=0).fetch(since=None))

    assert [j.external_id for j in out] == ["wellstar:JR-79547", "wellstar:JR-63692"]


def test_bad_site_line_is_skipped_with_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="shortlist.sources.ats.workday"):
        src = WorkdaySource(["https://boards.greenhouse.io/acme"], ["epic"], delay_s=0)
    assert list(src.fetch(since=None)) == []
    assert "not a Workday career-site URL" in caplog.text


@respx.mock
def test_title_filter_skips_detail_calls_for_titles_that_cannot_fit() -> None:
    """A fuzzy Workday search (PACS also finds PACU) must not cost a detail call per miss."""
    _mock_wellstar()

    src = WorkdaySource([WELLSTAR], ["epic"], delay_s=0, title_filter=lambda t: "Analyst" in t)
    out = list(src.fetch(since=None))

    assert [j.external_id for j in out] == ["wellstar:JR-82078", "wellstar:JR-63692"]
    get_calls = [c for c in respx.calls if c.request.method == "GET"]
    assert len(get_calls) == 2  # the Director posting never got a detail call


@respx.mock
def test_failed_search_skips_only_that_query() -> None:
    """A search that keeps failing drops one query, not the whole site."""
    search = respx.post(f"{API}/jobs").mock(
        side_effect=[
            httpx.Response(500),
            httpx.Response(500),
            httpx.Response(500),
            httpx.Response(500),  # "epic" gives up after 4 tries
            httpx.Response(200, json=_load("search_page2.json") | {"total": 1}),
        ]
    )
    respx.get(url__regex=rf"{API}/job/.*").mock(
        return_value=httpx.Response(200, json=_load("detail_JR-63692.json"))
    )

    out = list(WorkdaySource([WELLSTAR], ["epic", "beaker"], delay_s=0).fetch(since=None))

    assert search.call_count == 5
    assert [j.external_id for j in out] == ["wellstar:JR-63692"]


@respx.mock
def test_logs_progress_per_site(caplog: pytest.LogCaptureFixture) -> None:
    _mock_wellstar()
    src = WorkdaySource(["Wellstar Health | " + WELLSTAR], ["epic"], delay_s=0)
    with caplog.at_level(logging.INFO, logger="shortlist.sources.ats.workday"):
        list(src.fetch(since=None))

    progress = [r.getMessage() for r in caplog.records if getattr(r, "progress", False)]
    assert progress == [
        "workday: searching Wellstar Health (1 of 1)",
        'workday: Wellstar Health: search 1 of 1, "epic"',
        'workday: Wellstar Health: "epic" found 3 postings, 3 match your titles, 3 new',
        "workday: Wellstar Health: saved 3 of 3 new jobs",
        "workday: Wellstar Health: 3 jobs",
    ]


@respx.mock
def test_progress_counts_skipped_titles_and_known_postings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _mock_wellstar()
    page1 = _load("search_page1.json")["jobPostings"]
    src = WorkdaySource([WELLSTAR], ["epic"], delay_s=0, title_filter=lambda t: "Analyst" in t)
    src.remember({f"https://x/wellstarcareers{page1[0]['externalPath']}"})
    with caplog.at_level(logging.INFO, logger="shortlist.sources.ats.workday"):
        list(src.fetch(since=None))

    progress = [r.getMessage() for r in caplog.records if getattr(r, "progress", False)]
    assert 'workday: Wellstar: "epic" found 3 postings, 2 match your titles, 1 new' in progress


@respx.mock
def test_rate_limit_wait_is_logged_in_plain_words(caplog: pytest.LogCaptureFixture) -> None:
    respx.post(f"{API}/jobs").mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json={"total": 0, "jobPostings": []})]
    )
    with caplog.at_level(logging.WARNING, logger="shortlist.sources.ats.workday"):
        list(WorkdaySource([WELLSTAR], ["epic"], delay_s=0).fetch(since=None))

    messages = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("workday: wellstar is limiting requests; waiting") for m in messages)
    assert not any(m.startswith("Retrying") for m in messages)


WELLSTAR_KEY = "wellstar.wd1.myworkdayjobs.com/wellstarcareers"


@respx.mock
def test_rate_limited_site_is_reported_after_one_retry() -> None:
    """Still 429 after one retry: the site is throttling us, so skip its other queries."""
    search = respx.post(f"{API}/jobs").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "3600"})
    )

    src = WorkdaySource(["Wellstar Health | " + WELLSTAR], ["epic", "beaker", "pacs"], delay_s=0)
    out = list(src.fetch(since=None))

    assert out == []
    assert search.call_count == 2  # one try plus one retry, then the site is left alone
    assert src.target_outcomes() == {
        WELLSTAR_KEY: RateLimitHit(label="Wellstar Health", retry_after=3600.0)
    }


@respx.mock
def test_rate_limited_detail_also_stops_the_site() -> None:
    respx.post(f"{API}/jobs").mock(
        return_value=httpx.Response(200, json=_load("search_page2.json") | {"total": 1})
    )
    detail = respx.get(url__regex=rf"{API}/job/.*").mock(return_value=httpx.Response(429))

    src = WorkdaySource([WELLSTAR], ["epic", "beaker"], delay_s=0)
    assert list(src.fetch(since=None)) == []
    assert detail.call_count == 2
    assert src.target_outcomes()[WELLSTAR_KEY] == RateLimitHit(label="Wellstar")


@respx.mock
def test_clean_site_is_reported_without_a_hit() -> None:
    _mock_wellstar()
    src = WorkdaySource([WELLSTAR], ["epic"], delay_s=0)
    list(src.fetch(since=None))
    assert src.target_outcomes() == {WELLSTAR_KEY: None}


@respx.mock
def test_paused_site_is_skipped_with_a_progress_line(caplog: pytest.LogCaptureFixture) -> None:
    choa = respx.post(
        "https://choa.wd12.myworkdayjobs.com/wday/cxs/choa/externalcareers/jobs"
    ).mock(return_value=httpx.Response(200, json={"total": 0, "jobPostings": []}))
    _mock_wellstar()
    until = datetime.now(UTC) + timedelta(hours=2)

    src = WorkdaySource(
        ["Choa | https://choa.wd12.myworkdayjobs.com/externalcareers", WELLSTAR],
        ["epic"],
        delay_s=0,
    )
    src.skip_targets({"choa.wd12.myworkdayjobs.com/externalcareers": until})
    with caplog.at_level(logging.INFO, logger="shortlist.sources.ats.workday"):
        out = list(src.fetch(since=None))

    assert choa.call_count == 0
    assert len(out) == 3
    progress = [r.getMessage() for r in caplog.records if getattr(r, "progress", False)]
    assert f"workday: Choa paused until {clock(until)} (rate limited); skipping" in progress
    assert "choa.wd12.myworkdayjobs.com/externalcareers" not in src.target_outcomes()
