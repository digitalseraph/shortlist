"""Bundled US place list: validation and autocomplete."""

from __future__ import annotations

import pytest

from shortlist import places


def test_canonical_ignores_case_and_spacing() -> None:
    assert places.canonical("  brunswick,   ga ") == "Brunswick, GA"


def test_canonical_rejects_unknown_place() -> None:
    assert places.canonical("Brunswik, GA") is None


def test_remote_is_a_place() -> None:
    assert places.canonical("remote") == "Remote"


def test_suggest_finds_brunswick() -> None:
    assert "Brunswick, GA" in places.suggest("brun")


def test_suggest_short_query_returns_nothing() -> None:
    assert places.suggest("b") == []


def test_suggest_respects_limit() -> None:
    assert len(places.suggest("sa", limit=3)) == 3


def test_suggest_puts_prefix_matches_first(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["East Augusta, GA", "Augusta, GA", "Augusta, ME"]
    monkeypatch.setattr(places, "_index", lambda: tuple((n.lower(), n) for n in names))
    assert places.suggest("augusta") == ["Augusta, GA", "Augusta, ME", "East Augusta, GA"]


@pytest.mark.parametrize(
    "location",
    [
        "Remote, United Kingdom",
        "Remote - India",
        "Remote, Israel; Remote, Poland; Remote, United Kingdom",
        "Canada - Remote (ON, AB, BC, or NS Only)",
        "Europe",
        "Home based - EMEA",
        "Toronto, ON",
        "Remote - Bengaluru, India",
    ],
)
def test_outside_us(location: str) -> None:
    assert places.outside_us(location) is True


@pytest.mark.parametrize(
    "location",
    [
        "Remote",
        "Worldwide",
        "Remote, Canada; Remote, United States",
        "Remote - US: Select locations",
        "USA, Canada, USA timezones",
        "North America",
        "Home Based - Americas; Home based - EMEA",
        "London, UK; Remote-Friendly (Travel-Required) | San Francisco, CA",
        "Atlanta, GA",
        "Remote U.S.",
        "",
    ],
)
def test_not_outside_us(location: str) -> None:
    assert places.outside_us(location) is False
