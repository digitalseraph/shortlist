"""Upload shows a preview; only an explicit save writes resume.md."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist.resume_import import MAX_RESUME_BYTES
from shortlist_web.app import create_app


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


@pytest.fixture
def client(env: Path) -> TestClient:
    return TestClient(create_app())


def test_upload_previews_without_writing(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    r = client.post(
        "/p/david/resume/upload",
        files={"file": ("resume.md", b"# David\n\nStaff Engineer", "text/markdown")},
    )
    assert r.status_code == 200
    assert "Staff Engineer" in r.text
    assert not prof.resume_path.exists()


def test_save_writes_resume_md(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    r = client.post("/p/david/resume", data={"text": "# David\n\nStaff Engineer"})
    assert r.status_code == 200
    assert prof.resume_path.read_text() == "# David\n\nStaff Engineer"


def test_upload_keeps_the_original_file(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    client.post(
        "/p/david/resume/upload",
        files={"file": ("resume.md", b"# David", "text/markdown")},
    )
    assert prof.original_resume_path.read_bytes() == b"# David"


def test_export_downloads_rendered_file(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = profiles.create("david", "David Miller")
    prof.resume_path.write_text("# David")

    def fake_pdf(md: Path, out: Path, **_: object) -> None:
        out.write_bytes(b"%PDF-fake")

    monkeypatch.setattr("shortlist.resume_export.render_md_to_pdf", fake_pdf)
    r = client.get("/p/david/resume/export.pdf")
    assert r.status_code == 200
    assert r.content == b"%PDF-fake"
    assert r.headers["content-type"] == "application/pdf"
    assert 'filename="David_Miller_Resume.pdf"' in r.headers["content-disposition"]


def test_resume_page_reports_last_pdf_page_count(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = profiles.create("david", "David")
    prof.resume_path.write_text("# David")
    pdf = prof.output_dir / "resume" / "David_Resume.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-")
    monkeypatch.setattr("shortlist_web.routes.resume.pdf_page_count", lambda path: 2)
    r = client.get("/p/david/resume")
    assert "Last PDF export: 2 pages." in r.text
    assert "fit on one" not in r.text


def test_export_without_saved_resume_is_404(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.get("/p/david/resume/export.docx")
    assert r.status_code == 404


def test_export_unknown_format_is_404(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    prof.resume_path.write_text("# David")
    assert client.get("/p/david/resume/export.rtf").status_code == 404


def test_export_reports_missing_pandoc(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    prof = profiles.create("david", "David")
    prof.resume_path.write_text("# David")
    monkeypatch.setattr("shutil.which", lambda _c: None)
    r = client.get("/p/david/resume/export.pdf")
    assert r.status_code == 503
    assert "pandoc not found" in r.text


def test_unsupported_upload_rejected(client: TestClient) -> None:
    profiles.create("david", "David")
    r = client.post(
        "/p/david/resume/upload",
        files={"file": ("resume.rtf", b"{\\rtf1}", "application/rtf")},
    )
    assert r.status_code == 400


def test_editor_prefills_from_disk(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    prof.resume_path.write_text("# Existing resume")
    r = client.get("/p/david/resume")
    assert "# Existing resume" in r.text


def test_save_bumps_mtime_so_the_embedding_cache_misses(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    prof.resume_path.write_text("old")
    before = prof.resume_path.stat().st_mtime_ns
    client.post("/p/david/resume", data={"text": "new"})
    assert prof.resume_path.stat().st_mtime_ns != before


def test_upload_filename_cannot_escape_the_profile(client: TestClient) -> None:
    prof = profiles.create("david", "David")
    client.post(
        "/p/david/resume/upload",
        files={"file": ("../../evil.md", b"x", "text/markdown")},
    )
    data_root = prof.db_path.parent
    assert not (data_root.parent.parent / "evil.md").exists()
    assert prof.original_resume_path.exists()


def test_oversized_upload_is_rejected(client: TestClient) -> None:
    """The route bounds its own read before extraction, not after.

    `extract_text` already rejects anything over MAX_RESUME_BYTES, but the
    route must not read the whole file into memory first to find that out -
    it reads at most MAX_RESUME_BYTES + 1 bytes, which is already enough to
    trigger the same rejection for a file this size or any larger one.
    """
    prof = profiles.create("david", "David")
    oversized = b"x" * (MAX_RESUME_BYTES + 1)
    r = client.post(
        "/p/david/resume/upload",
        files={"file": ("resume.txt", oversized, "text/plain")},
    )
    assert r.status_code == 400
    assert not prof.original_resume_path.exists()


# --- several resumes --------------------------------------------------------


def _two_resumes() -> profiles.Profile:
    prof = profiles.create("david", "David Miller")
    prof.resume_path.write_text("# Main resume")
    (prof.resume_path.parent / "resume.v2.md").write_text("# Second resume")
    return prof


def test_page_lists_resumes_and_marks_the_active_one(client: TestClient) -> None:
    _two_resumes()
    r = client.get("/p/david/resume")
    assert "?resume=v2" in r.text
    assert "In use" in r.text
    assert "# Main resume" in r.text


def test_view_another_resume(client: TestClient) -> None:
    _two_resumes()
    r = client.get("/p/david/resume?resume=v2")
    assert r.status_code == 200
    assert "# Second resume" in r.text
    assert 'name="resume" value="v2"' in r.text


def test_view_with_unsafe_name_is_404(client: TestClient) -> None:
    _two_resumes()
    assert client.get("/p/david/resume?resume=../db").status_code == 404


def test_save_writes_the_resume_being_edited(client: TestClient) -> None:
    prof = _two_resumes()
    client.post("/p/david/resume", data={"text": "# Edited two", "resume": "v2"})
    assert (prof.resume_path.parent / "resume.v2.md").read_text() == "# Edited two"
    assert prof.resume_path.read_text() == "# Main resume"


def test_save_with_unsafe_name_writes_nothing(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.post("/p/david/resume", data={"text": "x", "resume": "../../evil"})
    assert r.status_code == 400
    assert not (prof.resume_path.parent.parent / "evil.md").exists()


def test_use_this_one_switches_and_asks_for_a_rerank(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.post("/p/david/resume/use", data={"resume": "v2"})
    assert r.status_code == 200
    assert "Score jobs" in r.text
    assert profiles.load("david").resume_path == prof.resume_path.parent / "resume.v2.md"


def test_use_missing_resume_is_400(client: TestClient) -> None:
    _two_resumes()
    r = client.post("/p/david/resume/use", data={"resume": "nope"})
    assert r.status_code == 400
    assert profiles.load("david").active_resume == "main"


def test_save_as_new_copy(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.post("/p/david/resume/copy", data={"text": "# Nurse", "new_name": "nurse"})
    assert r.status_code == 200
    assert (prof.resume_path.parent / "resume.nurse.md").read_text() == "# Nurse"
    assert 'name="resume" value="nurse"' in r.text


def test_save_as_copy_refuses_an_existing_name(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.post("/p/david/resume/copy", data={"text": "# Clobber", "new_name": "v2"})
    assert r.status_code == 400
    assert (prof.resume_path.parent / "resume.v2.md").read_text() == "# Second resume"


def test_delete_asks_for_confirmation_first(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.get("/p/david/resume?resume=v2&delete=1")
    assert "Type v2 to confirm" in r.text
    r = client.post("/p/david/resume/delete", data={"resume": "v2", "confirm": "nope"})
    assert r.status_code == 400
    assert (prof.resume_path.parent / "resume.v2.md").exists()


def test_delete_with_confirmation_removes_it(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.post("/p/david/resume/delete", data={"resume": "v2", "confirm": "v2"})
    assert r.status_code == 200
    assert not (prof.resume_path.parent / "resume.v2.md").exists()


def test_delete_refuses_the_active_resume(client: TestClient) -> None:
    prof = _two_resumes()
    client.post("/p/david/resume/use", data={"resume": "v2"})
    r = client.post("/p/david/resume/delete", data={"resume": "v2", "confirm": "v2"})
    assert r.status_code == 400
    assert (prof.resume_path.parent / "resume.v2.md").exists()


def test_upload_into_a_new_named_resume(client: TestClient) -> None:
    prof = _two_resumes()
    r = client.post(
        "/p/david/resume/upload",
        data={"resume": "main", "new_name": "imported"},
        files={"file": ("cv.md", b"# Imported", "text/markdown")},
    )
    assert r.status_code == 200
    assert 'name="resume" value="imported"' in r.text
    assert not (prof.resume_path.parent / "resume.imported.md").exists()


def test_upload_into_the_resume_being_edited(client: TestClient) -> None:
    _two_resumes()
    r = client.post(
        "/p/david/resume/upload",
        data={"resume": "v2"},
        files={"file": ("cv.md", b"# Imported", "text/markdown")},
    )
    assert 'name="resume" value="v2"' in r.text


def test_upload_new_name_that_exists_is_refused(client: TestClient) -> None:
    _two_resumes()
    r = client.post(
        "/p/david/resume/upload",
        data={"resume": "main", "new_name": "v2"},
        files={"file": ("cv.md", b"# Imported", "text/markdown")},
    )
    assert r.status_code == 400


def test_export_a_named_resume(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _two_resumes()
    seen: list[str] = []

    def fake_pdf(md: Path, out: Path, **_: object) -> None:
        seen.append(md.read_text())
        out.write_bytes(b"%PDF-fake")

    monkeypatch.setattr("shortlist.resume_export.render_md_to_pdf", fake_pdf)
    r = client.get("/p/david/resume/export.pdf?resume=v2")
    assert r.status_code == 200
    assert seen == ["# Second resume"]
    assert 'filename="David_Miller_Resume_v2.pdf"' in r.headers["content-disposition"]


def test_export_unsafe_name_is_404(client: TestClient) -> None:
    _two_resumes()
    assert client.get("/p/david/resume/export.pdf?resume=../db").status_code == 404


def test_download_of_the_active_resume_keeps_the_plain_name(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = _two_resumes()
    client.post("/p/david/resume/use", data={"resume": "v2"})

    def fake_pdf(md: Path, out: Path, **_: object) -> None:
        out.write_bytes(md.read_bytes())

    monkeypatch.setattr("shortlist.resume_export.render_md_to_pdf", fake_pdf)
    r = client.get("/p/david/resume/export.pdf")
    assert 'filename="David_Miller_Resume.pdf"' in r.headers["content-disposition"]
    client.get("/p/david/resume/export.pdf?resume=main")
    out = prof.output_dir / "resume"
    assert (out / "David_Miller_Resume_v2.pdf").read_text() == "# Second resume"
    assert (out / "David_Miller_Resume.pdf").read_text() == "# Main resume"


def test_page_count_is_for_the_resume_being_viewed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    prof = _two_resumes()
    client.post("/p/david/resume/use", data={"resume": "v2"})
    pdf = prof.output_dir / "resume" / "David_Miller_Resume.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-")
    monkeypatch.setattr("shortlist_web.routes.resume.pdf_page_count", lambda path: 2)
    assert "Last PDF export: 2 pages" not in client.get("/p/david/resume?resume=v2").text
    assert "Last PDF export: 2 pages" in client.get("/p/david/resume?resume=main").text


def test_failed_copy_stays_on_the_edited_resume_and_keeps_the_text(client: TestClient) -> None:
    _two_resumes()
    r = client.post(
        "/p/david/resume/copy",
        data={"text": "# Unsaved edits", "resume": "v2", "new_name": "main"},
    )
    assert r.status_code == 400
    assert 'name="resume" value="v2"' in r.text
    assert "# Unsaved edits" in r.text


def test_failed_save_keeps_the_submitted_text(client: TestClient) -> None:
    _two_resumes()
    r = client.post("/p/david/resume", data={"text": "# Unsaved edits", "resume": "../evil"})
    assert r.status_code == 400
    assert "# Unsaved edits" in r.text
