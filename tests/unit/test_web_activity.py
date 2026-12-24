"""Plain-language wording for the activity panel."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from shortlist_web.activity import SourceBar, friendly_time, plain_summary


@pytest.mark.parametrize(
    ("kind", "summary", "expected"),
    [
        ("fetch", "fetched 12 jobs (1 errors)", "Fetched 12 jobs (1 errors)."),
        (
            "rank",
            "cosine_scored=40 | filtered=3 | llm_top_k=0 | llm=0 | cost=$0.0000",
            "Scored 40 jobs.",
        ),
        ("rerank", "reranked 5/6 | cost=$0.0100 | tokens=10/20", "Double-checked 5 jobs."),
        ("tailor", "tailored → /tmp/out ($0.0500)", "Your tailored resume is on the job's page."),
        ("fetch", None, ""),
    ],
)
def test_plain_summary_hides_operator_detail(kind: str, summary: str | None, expected: str) -> None:
    assert plain_summary(kind, summary) == expected


def test_friendly_time_says_today_for_today() -> None:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    assert friendly_time(now).startswith("today at ")


def test_friendly_time_names_the_day_otherwise() -> None:
    old = (datetime.now(UTC) - timedelta(days=40)).isoformat(timespec="seconds")
    assert " at " in friendly_time(old)
    assert not friendly_time(old).startswith("today")


@pytest.mark.parametrize(
    "key",
    [
        "weworkremotely",
        "jobspresso",
        "virtualvocations",
        "workingnomads",
        "powertofly",
        "workatastartup",
    ],
)
def test_single_request_sources_count_requests(key: str) -> None:
    bar = SourceBar(key, key, "running", done=0, total=1, label="", jobs=0)
    assert bar.steps == "0 of 1 request"


def test_welcome_to_the_jungle_counts_companies() -> None:
    bar = SourceBar("welcometothejungle", "WTTJ", "running", done=1, total=3, label="", jobs=0)
    assert bar.steps == "1 of 3 companies"
