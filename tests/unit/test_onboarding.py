"""The getting-started checklist, worked out from a person's real state."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from shortlist import onboarding, paths, profiles
from shortlist.config import DEFAULT_CONFIG_YAML
from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist.store import runs

RESUME = "# Sam\n\n" + "Ran PACS QA and DICOM routing for two hospitals. " * 6


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for var in ("LINKEDIN_LI_AT", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        monkeypatch.delenv(var, raising=False)
    return profiles.create("sam", "Sam")


def _progress(prof: profiles.Profile) -> onboarding.Checklist:
    return onboarding.progress(profiles.load(prof.slug), paths.config_path())


def _state(prof: profiles.Profile, key: str) -> str:
    step = _progress(prof).step(key)
    assert step is not None
    return step.state


def _prefs(prof: profiles.Profile, **changes: object) -> None:
    data = yaml.safe_load(prof.prefs_path.read_text())
    prof.prefs_path.write_text(yaml.safe_dump({**data, **changes}))


def _ready(prof: profiles.Profile) -> None:
    """Resume, real titles and one running source: steps 1 to 4 done."""
    prof.resume_path.write_text(RESUME)
    _prefs(prof, titles=["PACS Administrator"], hn_enabled=True)


def _job(prof: profiles.Profile, *, score: int | None = None) -> int:
    job = store_db.upsert_job(
        prof.db_path,
        RawJob(
            source="workday",
            external_id="1",
            company="Wellstar",
            title="PACS Administrator",
            url="https://example.com/1",
            posted_at=datetime.now(UTC),
        ),
    )
    if score is not None:
        store_db.update_score(prof.db_path, job.id, score=score, reason="t", model="cosine")
    return job.id


def test_fresh_person_has_only_step_one_done(prof: profiles.Profile) -> None:
    checklist = _progress(prof)
    assert (checklist.done, checklist.required) == (1, 6)
    assert checklist.next_step is not None and checklist.next_step.key == "resume"
    assert checklist.step("fetch").state == "locked"  # type: ignore[union-attr]
    assert checklist.step("rank").state == "locked"  # type: ignore[union-attr]
    assert checklist.show


def test_required_steps_are_numbered_one_to_six(prof: profiles.Profile) -> None:
    numbers = [s.number for s in _progress(prof).required_steps]
    assert numbers == [1, 2, 3, 4, 5, 6]
    assert [s.key for s in _progress(prof).optional_steps] == ["ai_key", "tailor", "apply"]


def test_short_resume_needs_attention(prof: profiles.Profile) -> None:
    prof.resume_path.write_text("x" * 50)
    assert _state(prof, "resume") == "attention"
    prof.resume_path.write_text(RESUME)
    assert _state(prof, "resume") == "done"


def test_seed_titles_are_not_done_and_own_titles_are(prof: profiles.Profile) -> None:
    assert _state(prof, "prefs") == "todo"
    _prefs(prof, titles=["MRI Technologist"])
    assert _state(prof, "prefs") == "done"


def test_no_place_and_no_remote_needs_attention(prof: profiles.Profile) -> None:
    _prefs(prof, titles=["French Teacher"], locations=[], remote_ok=False)
    assert _state(prof, "prefs") == "attention"


def test_broken_prefs_need_attention(prof: profiles.Profile) -> None:
    prof.prefs_path.write_text("titles: [unclosed\n")
    checklist = _progress(prof)
    assert checklist.step("prefs").state == "attention"  # type: ignore[union-attr]
    assert checklist.step("sources").state == "locked"  # type: ignore[union-attr]


def test_a_running_source_is_done(prof: profiles.Profile) -> None:
    assert _state(prof, "sources") == "todo"
    _prefs(prof, hn_enabled=True)
    assert _state(prof, "sources") == "done"


def test_source_missing_its_key_needs_attention(prof: profiles.Profile) -> None:
    _prefs(prof, adzuna_queries=["PACS"], search_locations=["Atlanta, GA"])
    step = _progress(prof).step("sources")
    assert step is not None and step.state == "attention"
    assert "needs a key" in step.detail


def test_place_search_without_search_places_needs_attention(prof: profiles.Profile) -> None:
    _prefs(prof, indeed_queries=["PACS"])
    step = _progress(prof).step("sources")
    assert step is not None and step.state == "attention"
    assert "no search places" in step.detail


def test_a_working_source_makes_the_step_done_despite_a_keyless_one(
    prof: profiles.Profile,
) -> None:
    _prefs(prof, hn_enabled=True, adzuna_queries=["PACS"], search_locations=["Atlanta, GA"])
    step = _progress(prof).step("sources")
    assert step is not None and step.state == "done"
    # The source without its key is still mentioned, as a note.
    assert "needs a key" in step.detail


def test_a_working_source_makes_setup_count_it(prof: profiles.Profile) -> None:
    _ready(prof)
    _prefs(prof, adzuna_queries=["PACS"], search_locations=["Atlanta, GA"])
    assert _progress(prof).step("sources").done  # type: ignore[union-attr]


def test_one_job_makes_fetch_done(prof: profiles.Profile) -> None:
    _ready(prof)
    assert _state(prof, "fetch") == "todo"
    _job(prof)
    assert _state(prof, "fetch") == "done"


def test_one_scored_job_makes_rank_done(prof: profiles.Profile) -> None:
    _ready(prof)
    _job(prof)
    assert _state(prof, "rank") == "todo"
    _job(prof, score=70)
    checklist = _progress(prof)
    assert checklist.step("rank").state == "done"  # type: ignore[union-attr]
    assert checklist.complete and not checklist.show


def test_a_tailor_output_makes_tailor_done(prof: profiles.Profile) -> None:
    jid = _job(prof)
    with store_db.connect(prof.db_path) as conn:
        conn.execute(
            "INSERT INTO tailor_outputs (job_id, output_dir, rendered_at) VALUES (?, ?, ?)",
            (jid, "/tmp/x", datetime.now(UTC).isoformat()),
        )
    assert _state(prof, "tailor") == "done"


def test_tailor_is_locked_until_ai_is_connected(
    prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    step = _progress(prof).step("tailor")
    assert step is not None and step.state == "locked" and step.detail == "Connect AI first."
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text(DEFAULT_CONFIG_YAML)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert _state(prof, "ai_key") == "done"


def test_missing_config_leaves_ai_step_to_do(prof: profiles.Profile) -> None:
    assert _state(prof, "ai_key") == "todo"


def test_unreadable_config_makes_ai_step_need_attention(prof: profiles.Profile) -> None:
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text("anthropic: [unclosed\n")
    assert _state(prof, "ai_key") == "attention"


def test_applied_job_makes_apply_done(prof: profiles.Profile) -> None:
    jid = _job(prof)
    assert _state(prof, "apply") == "todo"
    store_db.transition_status(prof.db_path, jid, "tailored")
    store_db.transition_status(prof.db_path, jid, "applied")
    assert _state(prof, "apply") == "done"


def test_running_fetch_shows_running(prof: profiles.Profile) -> None:
    _ready(prof)
    runs.start(prof.db_path, "fetch")
    checklist = _progress(prof)
    assert checklist.step("fetch").state == "running"  # type: ignore[union-attr]
    assert checklist.running == "fetch"


def test_failed_fetch_needs_attention_with_its_summary(prof: profiles.Profile) -> None:
    _ready(prof)
    run_id = runs.start(prof.db_path, "fetch")
    runs.finish(prof.db_path, run_id, "error", "network down")
    step = _progress(prof).step("fetch")
    assert step is not None and step.state == "attention"
    assert "network down" in step.detail


def test_empty_fetch_suggests_broader_search(prof: profiles.Profile) -> None:
    _ready(prof)
    run_id = runs.start(prof.db_path, "fetch")
    runs.finish(prof.db_path, run_id, "ok", "fetched 0 jobs")
    step = _progress(prof).step("fetch")
    assert step is not None and "No jobs found" in step.detail


def test_dismissed_hides_the_checklist(prof: profiles.Profile) -> None:
    profiles.update_meta(prof, {"getting_started_dismissed": True})
    checklist = _progress(prof)
    assert checklist.dismissed and not checklist.show


def test_progress_makes_a_bounded_number_of_queries(
    prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ready(prof)
    _job(prof, score=70)
    calls = 0
    real = store_db.connect

    @contextmanager
    def counting(path: Path) -> Iterator[Any]:
        nonlocal calls
        calls += 1
        with real(path) as conn:
            yield conn

    monkeypatch.setattr(store_db, "connect", counting)
    monkeypatch.setattr(runs, "connect", counting)
    _progress(prof)
    # Four counts, plus the run history and its schema check: no per-job queries.
    assert calls <= 7
