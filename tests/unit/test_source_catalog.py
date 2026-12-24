"""The source catalog: one described entry per source, and per-person on/off."""

from __future__ import annotations

from shortlist.config import Prefs
from shortlist.sources import catalog
from shortlist_tui.workers import _build_sources

ACCESS_KINDS = {"Company ATS API", "Job search API", "Feed", "Scraped"}


def _prefs(**overrides: object) -> Prefs:
    base: dict[str, object] = {
        "titles": ["Analyst"],
        "locations": [],
        "remote_ok": True,
        "comp_floor_usd": 0,
        "exclude_keywords": [],
        "seniority": [],
    }
    return Prefs.model_validate(base | overrides)


def _everything_configured() -> Prefs:
    """Prefs that switch on every built source."""
    values: dict[str, object] = {"search_locations": ["Atlanta, GA"]}
    for info in catalog.built():
        if info.flag:
            values[info.flag] = True
        for setting in info.fields:
            values[setting.name] = ["https://acme.wd1.myworkdayjobs.com/careers"]
    return _prefs(**values)


def test_every_source_the_app_can_build_is_in_the_catalog() -> None:
    built_names = {src.name for src in _build_sources(_everything_configured())}
    assert built_names == {info.key for info in catalog.built()}


def test_entries_are_unique_and_described() -> None:
    keys = [info.key for info in catalog.CATALOG]
    assert len(keys) == len(set(keys))
    for info in catalog.CATALOG:
        assert info.label and info.description and info.targets, info.key
        assert info.access in ACCESS_KINDS, info.key


def test_built_entries_point_at_real_prefs_fields() -> None:
    for info in catalog.built():
        assert info.fields or info.flag, info.key
        names = [setting.name for setting in info.fields] + ([info.flag] if info.flag else [])
        for name in names:
            assert name in Prefs.model_fields, (info.key, name)


def test_planned_entries_are_never_enabled() -> None:
    planned = [info for info in catalog.CATALOG if not info.built]
    assert {info.key for info in planned} == {"builtin", "dynamitejobs", "idealist", "careerhound"}
    for info in planned:
        assert catalog.is_enabled(_everything_configured(), info) is False


def test_list_source_is_on_when_it_has_entries_and_is_not_switched_off() -> None:
    lever = catalog.get("lever")
    assert catalog.is_enabled(_prefs(lever_companies=["acme"]), lever) is True
    assert catalog.is_enabled(_prefs(lever_companies=[]), lever) is False
    off = _prefs(lever_companies=["acme"], disabled_sources=["lever"])
    assert catalog.is_enabled(off, lever) is False


def test_flag_source_follows_its_flag() -> None:
    remotive = catalog.get("remotive")
    assert catalog.is_enabled(_prefs(remotive_enabled=True), remotive) is True
    assert catalog.is_enabled(_prefs(remotive_enabled=False), remotive) is False


def test_label_names_every_source_a_job_can_come_from() -> None:
    from shortlist.models import MANUAL_SOURCE

    assert catalog.label("lever") == catalog.get("lever").label
    assert catalog.label(MANUAL_SOURCE) == "Added by you"
    # A source dropped from the catalog still shows, by its key.
    assert catalog.label("old_board") == "old_board"
