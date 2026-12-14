"""The getting-started checklist, worked out from real state on every call.

Nothing about progress is stored except the "dismissed" flag in the person's
profile.yaml: each step looks at the files and database it depends on, so
the checklist can never drift from what is actually set up. Domain layer, so
the TUI could show the same checklist.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from shortlist.config import Prefs, load_config, load_prefs
from shortlist.profiles import Profile
from shortlist.sources import catalog
from shortlist.store import db as store_db
from shortlist.store import runs

State = Literal["todo", "done", "attention", "running", "locked"]

# The engineering seed titles: still there means the person never said what they want.
SEED_TITLES = ("Senior Backend Engineer", "Staff Engineer")
# A pasted resume shorter than this is almost certainly not the whole thing.
MIN_RESUME_CHARS = 200
# Sources that search by place, so they need at least one search location.
_PLACE_SEARCH_SOURCES = frozenset(
    {"indeed", "linkedin", "glassdoor", "usajobs", "adzuna", "jooble"}
)
_APPLIED_STATUSES = ("applied", "screen", "interview", "offer", "rejected")
_RECENT_RUNS = 20


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    why: str
    state: State
    detail: str = ""
    href: str = ""
    action_label: str = ""
    required: bool = True
    # "post" steps are buttons that start a run; "get" steps link to a page.
    method: Literal["get", "post"] = "get"
    number: int = 0  # position among the required steps, from 1

    @property
    def done(self) -> bool:
        return self.state == "done"


@dataclass(frozen=True)
class Checklist:
    steps: tuple[Step, ...]
    done: int
    required: int
    next_step: Step | None
    running: str | None  # the kind of run going ("fetch" or "rank"), if any
    dismissed: bool = False

    @property
    def complete(self) -> bool:
        return self.done == self.required

    @property
    def show(self) -> bool:
        """Whether the sidebar, nav and Jobs page should point at the checklist."""
        return not self.complete and not self.dismissed

    @property
    def required_steps(self) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if s.required)

    @property
    def optional_steps(self) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if not s.required)

    def step(self, key: str) -> Step | None:
        return next((s for s in self.steps if s.key == key), None)


def _prefs(profile: Profile) -> tuple[Prefs | None, str]:
    try:
        return load_prefs(profile.prefs_path), ""
    except (OSError, ValueError, yaml.YAMLError) as exc:  # ValidationError is a ValueError
        return None, f"Your preferences can't be read ({exc}). Fix them under Advanced."


def _resume_step(profile: Profile, base: str) -> Step:
    step = Step(
        "resume",
        "Add your resume",
        "Shortlist compares every job to it, so this comes first.",
        "todo",
        href=f"{base}/resume?from=start",
        action_label="Add your resume",
    )
    path = profile.resume_path
    if not path.exists():
        return step
    if len(path.read_text(errors="replace").strip()) < MIN_RESUME_CHARS:
        detail = "Your resume looks very short. Paste the full text."
        return replace(step, state="attention", detail=detail)
    return replace(step, state="done")


def _prefs_step(prefs: Prefs | None, error: str, base: str) -> Step:
    step = Step(
        "prefs",
        "Say what you want and where",
        "Job titles, places and the lowest pay you'd take. Jobs that miss these are hidden.",
        "todo",
        href=f"{base}/settings?from=start#what",
        action_label="Set your preferences",
    )
    if prefs is None:
        return replace(step, state="attention", detail=error)
    if tuple(prefs.titles) == SEED_TITLES:
        return step
    if not prefs.locations and not prefs.remote_ok:
        detail = "No places set and remote is off, so every job is hidden."
        return replace(step, state="attention", detail=detail)
    return replace(step, state="done")


def _sources_step(prefs: Prefs | None, base: str) -> Step:
    step = Step(
        "sources",
        "Choose where to look",
        "Pick the job sites and employers to search.",
        "todo",
        href=f"{base}/sources?from=start",
        action_label="Choose sources",
    )
    if prefs is None:
        return replace(step, state="locked", detail="Fix your preferences first.")
    enabled = [info for info in catalog.built() if catalog.is_enabled(prefs, info)]
    if not enabled:
        return step
    problems = [p for info in enabled if (p := _source_problem(info, prefs))]
    if len(problems) < len(enabled):
        # At least one source can search, so the step is done. The others are
        # a quiet note, not a blocker.
        return replace(step, state="done", detail=" ".join(problems))
    return replace(step, state="attention", detail=problems[0])


def _source_problem(info: catalog.SourceInfo, prefs: Prefs) -> str:
    """Why an enabled source can't search yet, or "" when it can."""
    if any(not os.environ.get(name) for name in info.env):
        return f"{info.label} needs a key that isn't set. Ask whoever set up Shortlist."
    if info.key in _PLACE_SEARCH_SOURCES and not prefs.search_locations:
        return (
            f"{info.label} searches by place, but no search places are set. "
            "Add one under Preferences."
        )
    return ""


def _ai_step(config_path: Path, base: str) -> Step:
    step = Step(
        "ai_key",
        "Connect AI (optional)",
        "Needed to tailor resumes and double-check matches. Matching works without it.",
        "todo",
        detail="This step is for whoever set up Shortlist.",
        href=f"{base}/settings?from=start#shared",
        action_label="Open shared settings",
        required=False,
    )
    if not config_path.exists():
        # Still "todo": an operator step shouldn't look like the person's mistake.
        return step
    try:
        key_var = load_config(config_path).anthropic.key_env_var
    except (OSError, ValidationError, yaml.YAMLError):
        return replace(step, state="attention", detail="The shared settings file can't be read.")
    return replace(step, state="done", detail="") if os.environ.get(key_var) else step


def _first_missing(steps: list[Step], keys: tuple[str, ...]) -> Step | None:
    return next((s for s in steps if s.key in keys and not s.done), None)


def _locked(step: Step, blocker: Step | None, reason: str = "") -> Step:
    if blocker is None:
        return step
    return replace(step, state="locked", detail=reason or f"Finish “{blocker.title}” first.")


def progress(profile: Profile, config_path: Path) -> Checklist:
    """Every step's state for `profile`. A few cheap queries; safe on every page view."""
    base = f"/p/{profile.slug}"
    db = profile.db_path
    prefs, prefs_error = _prefs(profile)

    recent = runs.list_runs(db, limit=_RECENT_RUNS)
    going = {r.kind for r in recent if r.status == "running" and runs.active(db, r.kind)}
    last: dict[str, runs.Run] = {}
    for r in recent:
        if r.status != "running":
            last.setdefault(r.kind, r)

    person = Step(
        "person",
        f"Add {profile.display_name}",
        "Each person gets their own resume, jobs and board.",
        "done",
        href="/profiles",
        action_label="People",
    )
    steps = [
        person,
        _resume_step(profile, base),
        _prefs_step(prefs, prefs_error, base),
        _sources_step(prefs, base),
    ]
    ai = _ai_step(config_path, base)

    fetch = Step(
        "fetch",
        "Find your first jobs",
        "Searches the sources you picked. Takes a few minutes.",
        "todo",
        href=f"{base}/fetch",
        action_label="Find new jobs",
        method="post",
    )
    if store_db.count_jobs(db) > 0:
        fetch = replace(fetch, state="done")
    elif "fetch" in going:
        fetch = replace(fetch, state="running", detail="Finding jobs now.")
    elif (run := last.get("fetch")) is not None and run.status == "error":
        fetch = replace(fetch, state="attention", detail=f"The last search failed: {run.summary}")
    elif run is not None and run.status == "ok":
        detail = "No jobs found. Try more sources or broader titles."
        fetch = replace(fetch, state="attention", detail=detail)
    if not fetch.done and fetch.state != "running":
        fetch = _locked(fetch, _first_missing(steps, ("resume", "prefs", "sources")))
    steps.append(fetch)

    rank = Step(
        "rank",
        "Score your matches",
        "Puts the jobs most like your resume at the top.",
        "todo",
        href=f"{base}/rank?mode=no-llm",
        action_label="Score jobs",
        method="post",
    )
    if store_db.count_scored(db) > 0:
        rank = replace(rank, state="done")
    elif "rank" in going:
        rank = replace(rank, state="running", detail="Scoring jobs now.")
    elif (run := last.get("rank")) is not None and run.status == "error":
        rank = replace(rank, state="attention", detail=f"The last scoring failed: {run.summary}")
    if not rank.done and rank.state != "running":
        rank = _locked(rank, _first_missing(steps, ("resume", "fetch")))
    steps.append(rank)

    tailor = Step(
        "tailor",
        "Tailor a resume for one job (optional)",
        "Pick a job you like and get a resume and cover letter written for it.",
        "done" if store_db.count_tailored(db) > 0 else "todo",
        href=f"{base}/?sort=score&dir=desc",
        action_label="Pick a job",
        required=False,
    )
    if not tailor.done:
        if not ai.done:
            tailor = replace(tailor, state="locked", detail="Connect AI first.")
        else:
            tailor = _locked(tailor, _first_missing(steps, ("rank",)))
    applied = Step(
        "apply",
        "Track an application (optional)",
        "When you apply, mark it so Applications keeps your place.",
        "done" if store_db.count_in_status(db, _APPLIED_STATUSES) > 0 else "todo",
        href=f"{base}/applications",
        action_label="Open applications",
        required=False,
    )

    numbered = [replace(s, number=i) for i, s in enumerate(steps, start=1)]
    required = tuple(numbered)
    done = sum(s.done for s in required)
    next_step = next((s for s in required if not s.done), None)
    running = next((k for k in ("fetch", "rank") if k in going), None)
    return Checklist(
        steps=(*required, ai, tailor, applied),
        done=done,
        required=len(required),
        next_step=next_step,
        running=running,
        dismissed=profile.getting_started_dismissed,
    )
