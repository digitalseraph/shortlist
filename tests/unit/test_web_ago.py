"""Posted ages read as words: "2 days ago", not "2d"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from shortlist_web.routes._shared import ago

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("days", "text"),
    [
        (0, "today"),
        (1, "yesterday"),
        (2, "2 days ago"),
        (13, "13 days ago"),
        (14, "2 weeks ago"),
        (59, "8 weeks ago"),
        (60, "2 months ago"),
        (364, "12 months ago"),
        (365, "1 year ago"),
        (800, "2 years ago"),
    ],
)
def test_ago_in_words(days: int, text: str) -> None:
    assert ago(NOW - timedelta(days=days, hours=1), now=NOW) == text


def test_ago_handles_missing_and_naive_dates() -> None:
    assert ago(None) == ""
    naive = (NOW - timedelta(days=3)).replace(tzinfo=None)
    assert ago(naive, now=NOW) == "3 days ago"
