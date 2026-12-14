"""Several resumes per person, kept as Markdown files in the profile's data dir.

"main" is `resume.md`; any other name N is `resume.N.md`, so hand-made files
like `resume.v1.md` show up as "v1" with no migration. `active_resume` in
profile.yaml picks the one ranking and tailoring read, via
`Profile.resume_path`. Names go into file paths, so every entry point
validates them first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from shortlist.profiles import Profile

MAIN = "main"
_NAME = r"[a-z0-9][a-z0-9-]{0,31}"
_NAME_RE = re.compile(rf"^{_NAME}\Z")
_FILE_RE = re.compile(rf"^resume\.({_NAME})\.md\Z")


class ResumeError(ValueError):
    """A bad resume name, or an action the resume's state does not allow."""


@dataclass(frozen=True)
class ResumeInfo:
    name: str
    path: Path
    is_active: bool
    modified: datetime


def validate_name(name: str) -> str:
    if not _NAME_RE.match(name):
        raise ResumeError(
            f"invalid resume name {name!r}; use 1-32 characters of a-z, 0-9 and -, "
            "starting with a letter or digit"
        )
    return name


def resume_file(data_dir: Path, name: str) -> Path:
    """The file for resume `name` in `data_dir`."""
    validate_name(name)
    return data_dir / ("resume.md" if name == MAIN else f"resume.{name}.md")


def active_name(data_dir: Path, configured: object) -> str:
    """The configured active resume, or "main" when it is unset, invalid or missing."""
    ok = isinstance(configured, str) and _NAME_RE.match(configured)
    if ok and resume_file(data_dir, str(configured)).exists():
        return str(configured)
    return MAIN


def _dir(profile: Profile) -> Path:
    # Every resume sits next to the active one, in the profile's data dir.
    return profile.resume_path.parent


def path_for(profile: Profile, name: str) -> Path:
    return resume_file(_dir(profile), name)


def list_resumes(profile: Profile) -> list[ResumeInfo]:
    """Saved resumes, "main" first, then by name."""
    found: list[tuple[str, Path]] = []
    main = path_for(profile, MAIN)
    if main.exists():
        found.append((MAIN, main))
    others = []
    for path in _dir(profile).glob("resume.*.md"):
        m = _FILE_RE.match(path.name)
        if m and m.group(1) != MAIN and path.is_file():
            others.append((m.group(1), path))
    found += sorted(others)
    return [
        ResumeInfo(
            name=name,
            path=path,
            is_active=name == profile.active_resume,
            modified=datetime.fromtimestamp(path.stat().st_mtime),
        )
        for name, path in found
    ]


def set_active(profile: Profile, name: str) -> None:
    """Record `name` as the active resume, keeping profile.yaml's other keys."""
    if not path_for(profile, name).exists():
        raise ResumeError(f"no resume named {name!r}")
    meta_path = _dir(profile) / "profile.yaml"
    try:
        meta = yaml.safe_load(meta_path.read_text()) if meta_path.exists() else None
    except yaml.YAMLError as exc:
        raise ResumeError(f"can't read {meta_path}; fix its YAML first: {exc}") from exc
    meta = meta if isinstance(meta, dict) else {}
    meta["active_resume"] = name
    # Write a temp file then swap it in, so a failed write never leaves a
    # half-written profile.yaml behind.
    tmp = meta_path.with_name(f".{meta_path.name}.tmp")
    tmp.write_text(yaml.safe_dump(meta, sort_keys=False))
    try:
        tmp.replace(meta_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def save(profile: Profile, name: str, text: str, *, new: bool = False) -> Path:
    """Write resume `name`. With `new`, refuse to overwrite one that exists."""
    path = path_for(profile, name)
    if new and path.exists():
        raise ResumeError(f"a resume named {name!r} already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def copy_as(profile: Profile, new_name: str, from_name: str) -> Path:
    source = path_for(profile, from_name)
    if not source.exists():
        raise ResumeError(f"no resume named {from_name!r}")
    return save(profile, new_name, source.read_text(), new=True)


def delete(profile: Profile, name: str) -> None:
    """Delete a spare resume. "main" and the active one stay."""
    path = path_for(profile, name)
    if name == MAIN:
        raise ResumeError("the main resume can't be deleted")
    if name == profile.active_resume:
        raise ResumeError(f"{name!r} is in use; pick another resume first")
    if not path.exists():
        raise ResumeError(f"no resume named {name!r}")
    path.unlink()
