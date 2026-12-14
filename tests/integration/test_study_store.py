import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shortlist.models import RawJob
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist.study import (
    is_stale,
    load_study_list,
    resume_hash,
    run_study,
)

ITEMS = [
    {"requirement": "PACS", "status": "have", "evidence": "Ran PACS QA", "study": ""},
    {"requirement": "HL7", "status": "learn", "evidence": "", "study": "HL7 v2 basics"},
]


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "shortlist.db"
    store_db.migrate(path)
    return path


def _job(db: Path) -> int:
    return store_db.upsert_job(
        db,
        RawJob(
            source="greenhouse",
            external_id="n:1",
            company="Northside",
            title="Imaging IT Analyst",
            url="https://example.com/1",
            posted_at=datetime(2026, 11, 1, tzinfo=UTC),
            location="Atlanta, GA",
            remote=False,
            description_md="Support PACS and HL7 interfaces.",
        ),
    ).id


def _client(items: list[dict[str, str]] = ITEMS) -> MagicMock:
    msg = MagicMock()
    msg.content = [MagicMock(text=json.dumps(items))]
    msg.usage.input_tokens = 1000
    msg.usage.output_tokens = 300
    client = MagicMock()
    client.messages.create.return_value = msg
    return client


def test_run_study_persists_items_model_and_resume_hash(db: Path, tmp_path: Path) -> None:
    jid = _job(db)
    resume = tmp_path / "resume.md"
    resume.write_text("MRI technologist. Ran PACS QA.")

    run_study(db, jid, resume_path=resume, client=_client(), model="claude-haiku-4-5-20251001")

    saved = load_study_list(db, jid)
    assert saved is not None
    assert [i.requirement for i in saved.items] == ["PACS", "HL7"]
    assert saved.model == "claude-haiku-4-5-20251001"
    assert saved.resume_hash == resume_hash("MRI technologist. Ran PACS QA.")
    assert saved.created_at


def test_load_study_list_is_none_when_missing(db: Path) -> None:
    assert load_study_list(db, _job(db)) is None


def test_redo_replaces_previous_list(db: Path, tmp_path: Path) -> None:
    jid = _job(db)
    resume = tmp_path / "resume.md"
    resume.write_text("v1")
    run_study(db, jid, resume_path=resume, client=_client(), model="m")
    newer = [{"requirement": "DICOM", "status": "learn", "evidence": "", "study": "DICOM tags"}]
    run_study(db, jid, resume_path=resume, client=_client(newer), model="m")

    saved = load_study_list(db, jid)
    assert saved is not None
    assert [i.requirement for i in saved.items] == ["DICOM"]
    with store_db.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM study_lists").fetchone()[0] == 1


def test_stale_when_resume_changes(db: Path, tmp_path: Path) -> None:
    jid = _job(db)
    resume = tmp_path / "resume.md"
    resume.write_text("v1")
    run_study(db, jid, resume_path=resume, client=_client(), model="m")
    saved = load_study_list(db, jid)
    assert saved is not None
    assert not is_stale(saved, resume)

    resume.write_text("v2")
    assert is_stale(saved, resume)

    resume.unlink()
    assert is_stale(saved, resume)


def test_run_study_records_run_and_cost(db: Path, tmp_path: Path) -> None:
    jid = _job(db)
    resume = tmp_path / "resume.md"
    resume.write_text("r")
    run_study(db, jid, resume_path=resume, client=_client(), model="m")

    latest = runs.list_runs(db)[0]
    assert latest.kind == "study"
    assert latest.status == "ok"
    assert latest.summary and "2 items" in latest.summary
    with store_db.connect(db) as conn:
        cost, tokens = conn.execute(
            "SELECT cost_usd, tokens FROM events WHERE type = 'study.complete' AND job_id = ?",
            (jid,),
        ).fetchone()
    assert cost > 0
    assert tokens == 1300


def test_run_study_unknown_job_records_error(db: Path, tmp_path: Path) -> None:
    resume = tmp_path / "resume.md"
    resume.write_text("r")
    with pytest.raises(ValueError, match="not found"):
        run_study(db, 999, resume_path=resume, client=_client(), model="m")
    latest = runs.list_runs(db)[0]
    assert latest.kind == "study"
    assert latest.status == "error"
