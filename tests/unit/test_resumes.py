"""Several resumes per person: names, files, the active one and its guards."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from shortlist import profiles, resumes
from shortlist.resumes import ResumeError


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    p = profiles.create("sam", "Samantha Cooper")
    p.resume_path.write_text("# Main")
    return p


def _data(prof: profiles.Profile) -> Path:
    return prof.db_path.parent


@pytest.mark.parametrize("name", ["main", "v1", "a", "nurse-2026", "a" * 32])
def test_validate_name_accepts(name: str) -> None:
    assert resumes.validate_name(name) == name


@pytest.mark.parametrize(
    "name", ["", "-v1", "V1", "v.1", "a/b", "../x", "..", "a" * 33, "v1\n", "has space"]
)
def test_validate_name_rejects(name: str) -> None:
    with pytest.raises(ResumeError):
        resumes.validate_name(name)


def test_main_is_resume_md_and_others_get_their_name(prof: profiles.Profile) -> None:
    assert resumes.path_for(prof, "main") == _data(prof) / "resume.md"
    assert resumes.path_for(prof, "v2") == _data(prof) / "resume.v2.md"


def test_existing_versioned_files_show_up_without_migration(prof: profiles.Profile) -> None:
    (_data(prof) / "resume.v2.md").write_text("two")
    (_data(prof) / "resume.v1.md").write_text("one")
    (_data(prof) / "resume.v1.bak.md").write_text("ignored: not a valid name")
    (_data(prof) / "resume.main.md").write_text("ignored: main is resume.md")
    listed = resumes.list_resumes(prof)
    assert [r.name for r in listed] == ["main", "v1", "v2"]
    assert [r.is_active for r in listed] == [True, False, False]
    assert listed[1].path == _data(prof) / "resume.v1.md"


def test_set_active_moves_resume_path_and_keeps_other_keys(prof: profiles.Profile) -> None:
    resumes.save(prof, "v2", "two")
    resumes.set_active(prof, "v2")
    reloaded = profiles.load("sam")
    assert reloaded.active_resume == "v2"
    assert reloaded.resume_path == _data(prof) / "resume.v2.md"
    meta = yaml.safe_load((_data(prof) / "profile.yaml").read_text())
    assert meta == {"display_name": "Samantha Cooper", "active_resume": "v2"}


def test_set_active_on_malformed_profile_yaml_raises_resume_error(
    prof: profiles.Profile,
) -> None:
    resumes.save(prof, "v2", "two")
    meta = _data(prof) / "profile.yaml"
    meta.write_text("display_name: [unclosed\n")
    with pytest.raises(ResumeError, match="profile.yaml"):
        resumes.set_active(prof, "v2")
    assert meta.read_text() == "display_name: [unclosed\n"


def test_set_active_writes_profile_yaml_atomically(
    prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    resumes.save(prof, "v2", "two")
    meta = _data(prof) / "profile.yaml"
    before = meta.read_text()

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        resumes.set_active(prof, "v2")
    assert meta.read_text() == before
    assert sorted(p.name for p in _data(prof).glob("*profile.yaml*")) == ["profile.yaml"]


def test_set_active_refuses_a_missing_resume(prof: profiles.Profile) -> None:
    with pytest.raises(ResumeError):
        resumes.set_active(prof, "nope")


def test_active_pointing_at_a_missing_file_falls_back_to_main(prof: profiles.Profile) -> None:
    resumes.save(prof, "v2", "two")
    resumes.set_active(prof, "v2")
    (_data(prof) / "resume.v2.md").unlink()
    reloaded = profiles.load("sam")
    assert reloaded.active_resume == "main"
    assert reloaded.resume_path == _data(prof) / "resume.md"


def test_hand_edited_bad_active_name_falls_back_to_main(prof: profiles.Profile) -> None:
    (_data(prof) / "profile.yaml").write_text("display_name: Sam\nactive_resume: ../../etc\n")
    assert profiles.load("sam").resume_path == _data(prof) / "resume.md"


def test_save_new_refuses_to_overwrite(prof: profiles.Profile) -> None:
    resumes.save(prof, "v2", "two", new=True)
    with pytest.raises(ResumeError):
        resumes.save(prof, "v2", "again", new=True)
    assert resumes.path_for(prof, "v2").read_text() == "two"


def test_copy_as_duplicates_an_existing_resume(prof: profiles.Profile) -> None:
    out = resumes.copy_as(prof, "nurse", "main")
    assert out.read_text() == "# Main"
    with pytest.raises(ResumeError):
        resumes.copy_as(prof, "nurse", "main")
    with pytest.raises(ResumeError):
        resumes.copy_as(prof, "other", "missing")


def test_delete_removes_a_spare_resume(prof: profiles.Profile) -> None:
    resumes.save(prof, "v2", "two")
    resumes.delete(prof, "v2")
    assert not resumes.path_for(prof, "v2").exists()


def test_delete_refuses_main_and_the_active_one(prof: profiles.Profile) -> None:
    resumes.save(prof, "v2", "two")
    resumes.set_active(prof, "v2")
    active = profiles.load("sam")
    with pytest.raises(ResumeError):
        resumes.delete(active, "v2")
    with pytest.raises(ResumeError):
        resumes.delete(active, "main")
    assert resumes.path_for(active, "v2").exists()


def test_unsafe_names_never_touch_the_disk(prof: profiles.Profile) -> None:
    for bad in ("../escape", "a/b"):
        with pytest.raises(ResumeError):
            resumes.save(prof, bad, "x")
        with pytest.raises(ResumeError):
            resumes.delete(prof, bad)
    assert not (_data(prof).parent / "escape.md").exists()
