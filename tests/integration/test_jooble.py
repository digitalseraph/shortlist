"""Jooble fetching against a mocked API: key, body, Remote, paging, quota."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from shortlist.sources._ratelimit import RateLimitHit
from shortlist.sources.curated.jooble import KEY_ENV, JoobleSource

FIXTURE = Path(__file__).parent.parent / "fixtures" / "jooble" / "search.json"
API = "https://jooble.org/api/env-key"


def _payload() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def _full_page() -> dict[str, Any]:
    """50 jobs, so the source asks for the next page."""
    job = _payload()["jobs"][0]
    return {"totalCount": 500, "jobs": [{**job, "id": n} for n in range(50)]}


def _body(call: Any) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(call.request.content)
    return data


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "env-key")


def test_fetch_without_key_explains_what_to_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=KEY_ENV):
        JoobleSource(queries=["python"]).fetch(since=None)


@respx.mock
@pytest.mark.usefixtures("key")
def test_fetch_posts_the_search_to_the_key_url() -> None:
    route = respx.post(API).mock(return_value=httpx.Response(200, json=_payload()))
    jobs = list(JoobleSource(queries=["python"], locations=["Atlanta, GA"]).fetch(since=None))
    assert _body(route.calls.last) == {
        "keywords": "python",
        "location": "Atlanta, GA",
        "radius": "40",
        "page": 1,
        "ResultOnPage": 50,
    }
    assert len(jobs) == 2
    assert not any(j.remote for j in jobs)


@respx.mock
def test_passed_key_wins_over_the_environment(key: None) -> None:
    route = respx.post("https://jooble.org/api/passed").mock(
        return_value=httpx.Response(200, json=_payload())
    )
    list(JoobleSource(queries=["python"], api_key="passed").fetch(since=None))
    assert route.call_count == 1


@respx.mock
@pytest.mark.usefixtures("key")
def test_remote_searches_nationwide_but_trust_the_posting() -> None:
    route = respx.post(API).mock(return_value=httpx.Response(200, json=_payload()))
    jobs = list(JoobleSource(queries=["python"], locations=["Remote"]).fetch(since=None))
    body = _body(route.calls.last)
    assert body["keywords"] == "python remote"
    assert body["location"] == ""
    assert "radius" not in body
    # Searching for "<query> remote" finds on-site jobs too: these fixtures are
    # Atlanta and Marietta postings that never say remote.
    assert jobs and not any(j.remote for j in jobs)


@respx.mock
@pytest.mark.usefixtures("key")
def test_one_page_per_search_by_default() -> None:
    route = respx.post(API).mock(return_value=httpx.Response(200, json=_full_page()))
    jobs = list(JoobleSource(queries=["python"]).fetch(since=None))
    assert route.call_count == 1
    assert len(jobs) == 50


@respx.mock
@pytest.mark.usefixtures("key")
def test_paging_stops_at_a_short_page() -> None:
    route = respx.post(API).mock(
        side_effect=[
            httpx.Response(200, json=_full_page()),
            httpx.Response(200, json=_payload()),
        ]
    )
    jobs = list(JoobleSource(queries=["python"], max_pages=5).fetch(since=None))
    assert [_body(c)["page"] for c in route.calls] == [1, 2]
    assert len(jobs) == 52


@respx.mock
@pytest.mark.usefixtures("key")
def test_quota_429_stops_the_run_and_keeps_what_was_collected(
    caplog: pytest.LogCaptureFixture,
) -> None:
    route = respx.post(API).mock(
        side_effect=[httpx.Response(200, json=_payload()), httpx.Response(429)]
    )
    src = JoobleSource(queries=["python", "vue", "react"])
    jobs = list(src.fetch(since=None))
    assert route.call_count == 2  # the third search is never sent
    assert len(jobs) == 2
    assert "quota" in caplog.text
    assert "env-key" not in caplog.text


@respx.mock
@pytest.mark.usefixtures("key")
def test_quota_429_pauses_the_source_until_midnight_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    midnight = datetime(2026, 12, 15, tzinfo=UTC)
    monkeypatch.setattr("shortlist.sources.curated.jooble.next_utc_midnight", lambda: midnight)
    respx.post(API).mock(return_value=httpx.Response(429, headers={"Retry-After": "60"}))

    src = JoobleSource(queries=["python"])
    list(src.fetch(since=None))

    assert src.target_outcomes() == {"": RateLimitHit(retry_after=60.0, until=midnight)}


@respx.mock
@pytest.mark.usefixtures("key")
def test_search_without_a_429_is_reported_clean() -> None:
    respx.post(API).mock(return_value=httpx.Response(200, json=_payload()))
    src = JoobleSource(queries=["python"])
    list(src.fetch(since=None))
    assert src.target_outcomes() == {"": None}


@respx.mock
@pytest.mark.usefixtures("key")
def test_rejected_key_is_not_a_rate_limit() -> None:
    respx.post(API).mock(return_value=httpx.Response(403))
    src = JoobleSource(queries=["python"])
    list(src.fetch(since=None))
    assert src.target_outcomes() == {}


@respx.mock
@pytest.mark.usefixtures("key")
def test_rejected_key_stops_the_run() -> None:
    route = respx.post(API).mock(return_value=httpx.Response(403))
    assert list(JoobleSource(queries=["python", "vue"]).fetch(since=None)) == []
    assert route.call_count == 1


@respx.mock
@pytest.mark.usefixtures("key")
def test_other_errors_skip_the_search_without_leaking_the_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    route = respx.post(API).mock(
        side_effect=[httpx.Response(500), httpx.Response(200, json=_payload())]
    )
    jobs = list(JoobleSource(queries=["python", "vue"]).fetch(since=None))
    assert route.call_count == 2
    assert len(jobs) == 2
    assert "search failed" in caplog.text
    assert "env-key" not in caplog.text
