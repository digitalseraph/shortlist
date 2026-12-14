"""IcimsSource fetch against mocked iCIMS portals."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from shortlist.sources._ratelimit import RateLimitHit, clock
from shortlist.sources.ats.icims import IcimsSource

FIXTURES = Path(__file__).parent.parent / "fixtures" / "icims"
NS = "https://careers-northside.icims.com"
EMORY = "https://clinical-emory.icims.com"


def _html(name: str) -> httpx.Response:
    return httpx.Response(200, text=(FIXTURES / name).read_text())


def _mock_northside() -> respx.Route:
    search = respx.get(f"{NS}/jobs/search").mock(return_value=_html("northside_search.html"))
    # Both result cards get the same real job page; ids come from the search hit.
    respx.get(url__regex=rf"{NS}/jobs/(122805|120652)/[^/]+/job\?in_iframe=1$").mock(
        return_value=_html("northside_job_122805.html")
    )
    return search


@respx.mock
def test_fetch_reads_search_then_each_job_page() -> None:
    search = _mock_northside()
    src = IcimsSource(["Northside Hospital | careers-northside.icims.com"], ["PACS"], delay_s=0)
    jobs = list(src.fetch(since=None))

    assert [j.external_id for j in jobs] == ["careers-northside:122805", "careers-northside:120652"]
    assert all(j.source == "icims" and j.company == "Northside Hospital" for j in jobs)
    assert str(jobs[1].url) == f"{NS}/jobs/120652/ct-technologist-duluth-%28as-needed%29/job"
    assert jobs[0].location == "Lawrenceville, GA"
    # "Page 1 of 1": no second search request.
    assert search.call_count == 1
    params = search.calls[0].request.url.params
    assert dict(params) == {"ss": "1", "searchKeyword": "PACS", "in_iframe": "1", "pr": "0"}


@respx.mock
def test_fetch_dedupes_job_ids_across_queries() -> None:
    search = _mock_northside()
    jobs = list(IcimsSource([f"{NS}/"], ["PACS", "CT"], delay_s=0).fetch(since=None))
    assert len(jobs) == 2
    assert search.call_count == 2


@respx.mock
def test_fetch_pages_until_last_page_or_max_pages() -> None:
    search = respx.get(f"{NS}/jobs/search").mock(
        return_value=_html("northside_search_page2_of_8.html")
    )
    respx.get(url__regex=rf"{NS}/jobs/\d+/").mock(return_value=_html("northside_job_122805.html"))
    list(IcimsSource([NS], ["nurse"], max_pages=2, delay_s=0).fetch(since=None))
    assert [c.request.url.params["pr"] for c in search.calls] == ["0", "1"]


@respx.mock
def test_failing_portal_does_not_stop_the_next(caplog: pytest.LogCaptureFixture) -> None:
    respx.get(f"{EMORY}/jobs/search").mock(return_value=httpx.Response(404))
    _mock_northside()
    src = IcimsSource(
        ["not a portal", "clinical-emory.icims.com", "careers-northside.icims.com"],
        ["PACS"],
        delay_s=0,
    )
    jobs = list(src.fetch(since=None))
    assert {j.company for j in jobs} == {"Northside"}
    assert "not an iCIMS portal" in caplog.text
    assert "search failed for clinical-emory.icims.com" in caplog.text


@respx.mock
def test_failing_job_page_is_skipped() -> None:
    respx.get(f"{NS}/jobs/search").mock(return_value=_html("northside_search.html"))
    respx.get(url__regex=rf"{NS}/jobs/122805/").mock(return_value=httpx.Response(404))
    respx.get(url__regex=rf"{NS}/jobs/120652/").mock(
        return_value=_html("northside_job_122805.html")
    )
    jobs = list(IcimsSource([NS], ["PACS"], delay_s=0).fetch(since=None))
    assert [j.external_id for j in jobs] == ["careers-northside:120652"]


@respx.mock
def test_requests_are_spaced_by_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_northside()
    sleeps: list[float] = []
    monkeypatch.setattr("shortlist.sources.ats.icims.time.sleep", sleeps.append)
    list(IcimsSource([NS], ["PACS"], delay_s=5.0).fetch(since=None))
    # Three requests (search + two jobs): no wait before the first, ~5s before each other.
    assert len(sleeps) == 2
    assert all(4.0 < s <= 5.0 for s in sleeps)


@respx.mock
def test_logs_progress_per_portal(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    _mock_northside()
    src = IcimsSource(["Northside Hospital | careers-northside.icims.com"], ["PACS"], delay_s=0)
    with caplog.at_level(logging.INFO, logger="shortlist.sources.ats.icims"):
        list(src.fetch(since=None))

    progress = [r.getMessage() for r in caplog.records if getattr(r, "progress", False)]
    assert progress == [
        "icims: searching Northside Hospital (1 of 1)",
        'icims: Northside Hospital: search 1 of 1, "PACS"',
        'icims: Northside Hospital: "PACS" found 2 jobs, 2 not seen yet in this search',
        "icims: Northside Hospital: read 2 of 2 job pages",
        "icims: Northside Hospital: 2 jobs",
    ]


@respx.mock
def test_rate_limited_portal_is_reported_and_left_alone() -> None:
    """A 429 ends that portal's search for this run and gets it paused."""
    emory = respx.get(f"{EMORY}/jobs/search").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "120"})
    )
    _mock_northside()
    src = IcimsSource(
        ["Emory | clinical-emory.icims.com", "careers-northside.icims.com"],
        ["PACS", "RIS"],
        delay_s=0,
    )
    jobs = list(src.fetch(since=None))

    assert emory.call_count == 1  # the second query is never sent
    assert {j.company for j in jobs} == {"Northside"}
    assert src.target_outcomes() == {
        "clinical-emory.icims.com": RateLimitHit(label="Emory", retry_after=120.0),
        "careers-northside.icims.com": None,
    }


@respx.mock
def test_paused_portal_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    from datetime import UTC, datetime, timedelta

    emory = respx.get(f"{EMORY}/jobs/search").mock(return_value=_html("northside_search.html"))
    until = datetime.now(UTC) + timedelta(hours=6)
    src = IcimsSource(["Emory | clinical-emory.icims.com"], ["PACS"], delay_s=0)
    src.skip_targets({"clinical-emory.icims.com": until})
    with caplog.at_level(logging.INFO, logger="shortlist.sources.ats.icims"):
        assert list(src.fetch(since=None)) == []

    assert emory.call_count == 0
    assert f"icims: Emory paused until {clock(until)} (rate limited); skipping" in caplog.text
