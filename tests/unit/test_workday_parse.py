"""Workday site-line and posted-date parsing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from tenacity import RetryCallState

from shortlist.sources.ats.workday import (
    WorkdaySite,
    _is_retryable,
    _retry_wait,
    parse_posted_on,
    parse_site,
)

WELLSTAR = WorkdaySite(
    host="wellstar.wd1.myworkdayjobs.com",
    tenant="wellstar",
    site="wellstarcareers",
    company="Wellstar",
)


@pytest.mark.parametrize(
    "line",
    [
        "https://wellstar.wd1.myworkdayjobs.com/wellstarcareers",
        "https://wellstar.wd1.myworkdayjobs.com/wellstarcareers/",
        "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers",
        "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers/",
        "wellstar.wd1.myworkdayjobs.com/wellstarcareers",
        "  https://WELLSTAR.wd1.myworkdayjobs.com/wellstarcareers  ",
        # A pasted posting link still names the site first.
        "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers/job/X/Some-Job_JR-1",
    ],
)
def test_parse_site_accepts_common_url_forms(line: str) -> None:
    assert parse_site(line) == WELLSTAR


def test_parse_site_keeps_site_case_and_other_data_centers() -> None:
    site = parse_site("https://gmh.wd12.myworkdayjobs.com/External_Careers")
    assert (site.host, site.tenant, site.site) == (
        "gmh.wd12.myworkdayjobs.com",
        "gmh",
        "External_Careers",
    )


def test_parse_site_company_prefix_sets_label() -> None:
    site = parse_site(
        "Children's Healthcare of Atlanta | https://choa.wd12.myworkdayjobs.com/externalcareers"
    )
    assert site.company == "Children's Healthcare of Atlanta"
    assert site.tenant == "choa"
    assert site.site == "externalcareers"


def test_parse_site_derives_label_from_tenant() -> None:
    assert parse_site("https://nordic.wd1.myworkdayjobs.com/Nordic").company == "Nordic"


@pytest.mark.parametrize(
    "line",
    [
        "https://boards.greenhouse.io/acme",
        "https://example.com/wellstarcareers",
        "https://myworkdayjobs.com/wellstarcareers",
        "https://wellstar.wd1.myworkdayjobs.com/",
        "https://wellstar.wd1.myworkdayjobs.com/en-US",
        "not a url",
    ],
)
def test_parse_site_rejects_non_workday_urls(line: str) -> None:
    with pytest.raises(ValueError):
        parse_site(line)


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "days_back"),
    [
        ("Posted Today", 0),
        ("Posted Yesterday", 1),
        ("Posted 1 Day Ago", 1),
        ("Posted 3 Days Ago", 3),
        ("Posted 30+ Days Ago", 30),
    ],
)
def test_parse_posted_on_relative_phrases(text: str, days_back: int) -> None:
    assert parse_posted_on(text, NOW) == NOW - timedelta(days=days_back)


@pytest.mark.parametrize("text", [None, "", "Posted recently"])
def test_parse_posted_on_unknown_returns_none(text: str | None) -> None:
    assert parse_posted_on(text, NOW) is None


def _status_error(code: int, headers: dict[str, str] | None = None) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/x/jobs")
    response = httpx.Response(code, headers=headers or {}, request=request)
    return httpx.HTTPStatusError("err", request=request, response=response)


def _state_after(exc: BaseException) -> RetryCallState:
    state = RetryCallState(retry_object=None, fn=None, args=(), kwargs={})  # type: ignore[arg-type]
    state.set_exception((type(exc), exc, None))
    return state


def test_only_rate_limits_server_errors_and_network_errors_are_retried() -> None:
    assert _is_retryable(_status_error(429))
    assert _is_retryable(_status_error(503))
    assert _is_retryable(httpx.ConnectError("down"))
    assert not _is_retryable(_status_error(404))  # a closed posting won't come back


def test_rate_limit_waits_for_retry_after() -> None:
    assert _retry_wait(_state_after(_status_error(429, {"Retry-After": "7"}))) == 7
    assert _retry_wait(_state_after(_status_error(429, {"Retry-After": "600"}))) == 60  # capped
    assert _retry_wait(_state_after(_status_error(429))) == 15  # no header: default pause


def test_other_errors_back_off_briefly() -> None:
    assert 0 < _retry_wait(_state_after(_status_error(503))) <= 8


def test_parse_site_reads_a_local_marker() -> None:
    url = "https://wellstar.wd1.myworkdayjobs.com/wellstarcareers"
    site = parse_site(f"Wellstar | {url} | local")
    assert (site.company, site.site, site.local) == ("Wellstar", "wellstarcareers", True)
    assert parse_site(f"Wellstar | {url} | LOCAL").local is True
    assert parse_site(f"Wellstar | {url}").local is False
    with pytest.raises(ValueError, match="local"):
        parse_site(f"Wellstar | {url} | nearby")


def test_local_site_tags_job_locations() -> None:
    from shortlist.models import LOCAL_EMPLOYER_TAG
    from shortlist.sources.ats.workday import _normalize

    site = parse_site("Wellstar | https://wellstar.wd1.myworkdayjobs.com/wellstarcareers | local")
    posting = {"externalPath": "/job/Kennestone/RIS-Analyst_JR-1", "title": "RIS Analyst"}
    info = {"location": "Kennestone Hospital", "jobReqId": "JR-1"}
    now = datetime(2026, 12, 13, tzinfo=UTC)
    raw = _normalize(site, posting, info, now=now)
    assert raw.location == f"Kennestone Hospital {LOCAL_EMPLOYER_TAG}"


def test_rate_limit_waits_flat_without_retry_after_and_reads_http_dates() -> None:
    from email.utils import format_datetime

    soon = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert _retry_wait(_state_after(_status_error(429))) == 15.0
    assert 25 <= _retry_wait(_state_after(_status_error(429, {"Retry-After": soon}))) <= 30


def test_rate_limits_get_one_retry_other_errors_three() -> None:
    from shortlist.sources.ats.workday import _give_up

    def after(exc: BaseException, attempt: int) -> RetryCallState:
        state = _state_after(exc)
        state.attempt_number = attempt
        return state

    assert not _give_up(after(_status_error(429), 1))
    assert _give_up(after(_status_error(429), 2))
    assert not _give_up(after(_status_error(503), 3))
    assert _give_up(after(_status_error(503), 4))
