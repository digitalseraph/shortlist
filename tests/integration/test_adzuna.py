"""Adzuna fetching against a mocked API: keys, params, Remote, paging, errors."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from shortlist.sources._ratelimit import RateLimitHit
from shortlist.sources.curated.adzuna import APP_ID_ENV, APP_KEY_ENV, AdzunaSource

FIXTURE = Path(__file__).parent.parent / "fixtures" / "adzuna" / "search.json"
PAGE = "https://api.adzuna.com/v1/api/jobs/us/search/{}"


def _payload() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def _full_page() -> dict[str, Any]:
    """50 results, so the source asks for the next page."""
    job = _payload()["results"][0]
    return {"results": [{**job, "id": str(n)} for n in range(50)]}


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(APP_ID_ENV, "env-id")
    monkeypatch.setenv(APP_KEY_ENV, "env-key")


def test_fetch_without_keys_explains_what_to_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(APP_ID_ENV, raising=False)
    monkeypatch.delenv(APP_KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=APP_ID_ENV):
        AdzunaSource(queries=["python"]).fetch(since=None)


@respx.mock
@pytest.mark.usefixtures("keys")
def test_fetch_sends_keys_and_search_params() -> None:
    route = respx.get(PAGE.format(1)).mock(return_value=httpx.Response(200, json=_payload()))
    jobs = list(AdzunaSource(queries=["python"], locations=["Atlanta, GA"]).fetch(since=None))
    params = route.calls.last.request.url.params
    assert params["app_id"] == "env-id"
    assert params["app_key"] == "env-key"
    assert params["what"] == "python"
    assert params["where"] == "Atlanta, GA"
    assert params["distance"] == "40"
    assert params["max_days_old"] == "30"
    assert params["results_per_page"] == "50"
    assert params["content-type"] == "application/json"
    assert [j.external_id for j in jobs] == ["4930912345", "4930954321"]
    assert not any(j.remote for j in jobs)


@respx.mock
def test_passed_keys_win_over_the_environment(keys: None) -> None:
    route = respx.get(PAGE.format(1)).mock(return_value=httpx.Response(200, json=_payload()))
    list(AdzunaSource(queries=["python"], app_id="id", app_key="key").fetch(since=None))
    params = route.calls.last.request.url.params
    assert (params["app_id"], params["app_key"]) == ("id", "key")


@respx.mock
@pytest.mark.usefixtures("keys")
def test_remote_searches_nationwide_but_trust_the_posting() -> None:
    route = respx.get(PAGE.format(1)).mock(return_value=httpx.Response(200, json=_payload()))
    jobs = list(AdzunaSource(queries=["python"], locations=["Remote"]).fetch(since=None))
    params = route.calls.last.request.url.params
    assert params["what"] == "python remote"
    assert "where" not in params
    assert "distance" not in params
    # Searching for "<query> remote" finds on-site jobs too: these fixtures are
    # Atlanta and Marietta postings that never say remote.
    assert jobs and not any(j.remote for j in jobs)


@respx.mock
@pytest.mark.usefixtures("keys")
def test_paging_stops_at_a_short_page() -> None:
    p1 = respx.get(PAGE.format(1)).mock(return_value=httpx.Response(200, json=_full_page()))
    p2 = respx.get(PAGE.format(2)).mock(return_value=httpx.Response(200, json=_payload()))
    p3 = respx.get(PAGE.format(3)).mock(return_value=httpx.Response(200, json=_full_page()))
    jobs = list(AdzunaSource(queries=["python"], max_pages=3).fetch(since=None))
    assert (p1.call_count, p2.call_count, p3.call_count) == (1, 1, 0)
    assert len(jobs) == 52


@respx.mock
@pytest.mark.usefixtures("keys")
def test_paging_stops_at_max_pages() -> None:
    p1 = respx.get(PAGE.format(1)).mock(return_value=httpx.Response(200, json=_full_page()))
    p2 = respx.get(PAGE.format(2)).mock(return_value=httpx.Response(200, json=_full_page()))
    p3 = respx.get(PAGE.format(3)).mock(return_value=httpx.Response(200, json=_full_page()))
    list(AdzunaSource(queries=["python"]).fetch(since=None))
    assert (p1.call_count, p2.call_count, p3.call_count) == (1, 1, 0)


@respx.mock
@pytest.mark.usefixtures("keys")
def test_failed_search_is_logged_without_keys_and_others_continue(
    caplog: pytest.LogCaptureFixture,
) -> None:
    route = respx.get(PAGE.format(1)).mock(
        side_effect=[httpx.Response(500), httpx.Response(200, json=_payload())]
    )
    jobs = list(AdzunaSource(queries=["python", "vue"]).fetch(since=None))
    assert route.call_count == 2
    assert len(jobs) == 2
    assert "search failed" in caplog.text
    assert "env-key" not in caplog.text


@respx.mock
@pytest.mark.usefixtures("keys")
def test_429_stops_the_run_and_pauses_until_midnight_utc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    midnight = datetime(2026, 12, 15, tzinfo=UTC)
    monkeypatch.setattr("shortlist.sources.curated.adzuna.next_utc_midnight", lambda: midnight)
    route = respx.get(PAGE.format(1)).mock(
        side_effect=[httpx.Response(200, json=_payload()), httpx.Response(429)]
    )

    src = AdzunaSource(queries=["python", "vue", "react"])
    jobs = list(src.fetch(since=None))

    assert route.call_count == 2  # the third search is never sent
    assert len(jobs) == 2
    assert src.target_outcomes() == {"": RateLimitHit(until=midnight)}


@respx.mock
@pytest.mark.usefixtures("keys")
def test_429_with_retry_after_pauses_for_that_long() -> None:
    respx.get(PAGE.format(1)).mock(return_value=httpx.Response(429, headers={"Retry-After": "600"}))
    src = AdzunaSource(queries=["python"])
    before = datetime.now(UTC)
    list(src.fetch(since=None))

    hit = src.target_outcomes()[""]
    assert hit is not None and hit.until is not None
    assert hit.retry_after == 600.0
    assert timedelta(seconds=599) <= hit.until - before <= timedelta(seconds=602)


@respx.mock
@pytest.mark.usefixtures("keys")
def test_run_without_a_429_is_reported_clean() -> None:
    respx.get(PAGE.format(1)).mock(return_value=httpx.Response(200, json=_payload()))
    src = AdzunaSource(queries=["python"])
    list(src.fetch(since=None))
    assert src.target_outcomes() == {"": None}
