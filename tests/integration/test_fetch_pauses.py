"""The fetch loops (web/TUI worker and CLI) skip paused targets and save new pauses."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import pytest
from typer.testing import CliRunner

from shortlist import profiles
from shortlist.config import Prefs
from shortlist.models import RawJob
from shortlist.sources._ratelimit import RateLimitHit
from shortlist.sources.base import Source
from shortlist.store import pauses
from shortlist.store.db import migrate
from shortlist_tui import workers


class FakeSource(Source):
    """Reports `outcomes` after fetching and remembers what it was told to skip."""

    name: ClassVar[str] = "workday"

    def __init__(self, outcomes: dict[str, RateLimitHit | None]) -> None:
        self.outcomes = outcomes
        self.skipped: dict[str, datetime] = {}
        self.fetched = False

    def skip_targets(self, paused: Mapping[str, datetime]) -> None:
        self.skipped = dict(paused)

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        self.fetched = True
        return iter([])

    def target_outcomes(self) -> dict[str, RateLimitHit | None]:
        return self.outcomes if self.fetched else {}


def _prefs() -> Prefs:
    return Prefs.model_validate(
        {
            "titles": ["Analyst"],
            "locations": ["Remote"],
            "remote_ok": True,
            "comp_floor_usd": 0,
            "exclude_keywords": [],
            "seniority": [],
        }
    )


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "db.sqlite"
    migrate(path)
    return path


def _use(monkeypatch: pytest.MonkeyPatch, module: str, src: Source) -> None:
    monkeypatch.setattr(f"{module}._build_sources", lambda prefs: [src])


def test_worker_saves_a_rate_limited_target_and_logs_it(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, "shortlist_tui.workers", FakeSource({"a/x": RateLimitHit("Philips")}))
    lines: list[str] = []

    workers.fetch_all(db, _prefs(), progress=lines.append)

    [p] = pauses.active_pauses(db, "workday").values()
    assert (p.target, p.label, p.strikes) == ("a/x", "Philips", 1)
    assert any(line.startswith("workday: Philips paused until ") for line in lines)
    assert any(line.endswith("(rate limited)") for line in lines)


def test_worker_skips_paused_targets_and_resumes_after_expiry(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    pauses.pause(db, "workday", "a/x", label="Philips")  # 2 h from now
    pauses.pause(db, "workday", "b/y", label="Old", now=hour_ago - timedelta(hours=2))  # expired
    src = FakeSource({"b/y": None})
    _use(monkeypatch, "shortlist_tui.workers", src)

    workers.fetch_all(db, _prefs())

    assert set(src.skipped) == {"a/x"}
    # b/y was searched without a 429: its strikes are gone, so a new 429 starts at 1.
    assert pauses.pause(db, "workday", "b/y").strikes == 1


def test_worker_skips_a_whole_paused_source(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pauses.pause(db, "workday", "", until=datetime.now(UTC) + timedelta(hours=5))
    src = FakeSource({})
    _use(monkeypatch, "shortlist_tui.workers", src)
    lines: list[str] = []

    summary = workers.fetch_all(db, _prefs(), progress=lines.append)

    assert src.fetched is False
    assert "(1 cooled)" in summary
    assert any(
        line.startswith("workday: paused until ") and line.endswith("(rate limited); skipping")
        for line in lines
    )


def test_cli_fetch_saves_and_honours_pauses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shortlist.cli import app

    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    prof = profiles.create("david", "David")
    runner = CliRunner()
    runner.invoke(app, ["config", "init"])
    _use(monkeypatch, "shortlist.cli", FakeSource({"a/x": RateLimitHit("Philips", 60.0)}))

    result = runner.invoke(app, ["fetch", "--no-rank"])

    assert result.exit_code == 0, result.output
    assert "workday: Philips paused until" in result.output
    assert set(pauses.active_pauses(prof.db_path, "workday")) == {"a/x"}

    again = FakeSource({})
    _use(monkeypatch, "shortlist.cli", again)
    runner.invoke(app, ["fetch", "--no-rank"])
    assert set(again.skipped) == {"a/x"}
