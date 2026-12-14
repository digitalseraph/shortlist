"""Study list: which of a job's requirements the resume already meets, which
it meets but should word differently, and which still need learning.

Uses the cheaper rerank model: this is a per-job comparison of two texts with
short structured output, not long-form writing like tailoring. Cost is
recorded as a `study.complete` event; each run is saved to run history.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, TypeAdapter, ValidationError, model_validator

from shortlist.ranker.llm_rerank import estimate_cost
from shortlist.store import db as store_db
from shortlist.store.runs import recorded_run

logger = logging.getLogger(__name__)

Status = Literal["have", "reframe", "learn"]


class StudyItem(BaseModel):
    requirement: str
    status: Status
    evidence: str = ""
    study: str = ""
    # False when a "have" item's evidence isn't in the resume text, so the UI
    # can say so instead of trusting it. Set after parsing, not by the model.
    verified: bool = True

    @model_validator(mode="after")
    def _check_fields(self) -> StudyItem:
        # "have" and "reframe" must point at resume text; "learn" needs a pointer.
        if self.status in ("have", "reframe") and not self.evidence.strip():
            raise ValueError(f"{self.status!r} item needs resume evidence")
        if self.status == "learn" and not self.study.strip():
            raise ValueError("'learn' item needs a study pointer")
        return self


_ITEMS = TypeAdapter(list[StudyItem])


class StudyParseError(RuntimeError):
    pass


class StudyTruncatedError(RuntimeError):
    """The reply hit max_tokens. Retrying would cost a second call and likely
    stop at the same place, so this is not retried."""


@dataclass(frozen=True)
class StudyResult:
    items: list[StudyItem]
    model: str
    cost_usd: float
    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class SavedStudyList:
    items: list[StudyItem]
    model: str
    resume_hash: str
    created_at: str


SYSTEM = (
    "You help a job seeker prepare for screening calls. Compare the job's "
    "requirements with the candidate's resume. Return ONLY a JSON array. Each "
    'element: {"requirement": "<one requirement from the job>", '
    '"status": "have" | "reframe" | "learn", "evidence": "<text>", "study": "<text>"}.\n'
    "- have: the resume clearly shows it. evidence: quote the resume text that shows it.\n"
    "- reframe: the resume shows related experience in different words. evidence: "
    "quote the resume text, then say how to describe it in the job's terms.\n"
    '- learn: the resume does not show it. evidence: "". study: one short, concrete '
    'topic to read up on, for example "HL7 v2 message basics (ADT, ORM, ORU)". No URLs.\n'
    "Never invent experience, skills, employers, or numbers. Only quote what the "
    "resume says. If unsure whether the resume covers something, use learn.\n"
    "List each distinct requirement once, most important first, at most 15 items. "
    "No prose outside the JSON. No markdown fences."
)

_CORRECTIVE = (
    "Your previous response was not a valid JSON array in the required shape. "
    "Return ONLY the JSON array. have/reframe items need evidence quoted from "
    "the resume; learn items need a study topic."
)


def build_user_prompt(*, job_title: str, company: str, description: str, resume: str) -> str:
    return "\n".join(
        [
            f"JOB: {job_title} at {company}",
            "",
            "JOB DESCRIPTION:",
            description.strip(),
            "",
            "RESUME:",
            resume.strip(),
        ]
    )


def parse_study_output(text: str) -> list[StudyItem]:
    m = re.search(r"\[[\s\S]*\]", text)
    if not m:
        raise StudyParseError("no JSON array found in response")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise StudyParseError(f"invalid JSON: {e}") from e
    try:
        return _ITEMS.validate_python(data)
    except ValidationError as e:
        raise StudyParseError(f"unexpected study list shape: {e}") from e


def _squash(text: str) -> str:
    return " ".join(text.split()).lower()


def _mark_unverified(items: list[StudyItem], resume: str) -> list[StudyItem]:
    """Flag "have" items whose quoted evidence isn't in the resume (case and
    whitespace ignored)."""
    haystack = _squash(resume)
    return [
        item.model_copy(update={"verified": _squash(item.evidence.strip("\"'")) in haystack})
        if item.status == "have"
        else item
        for item in items
    ]


def _reply_text(msg: Any) -> str:
    """The first text block of a reply, or "" when there is none."""
    if msg.stop_reason == "max_tokens":
        raise StudyTruncatedError(
            "the study list was cut off at max_tokens; try again with a shorter description"
        )
    return next((b.text for b in msg.content if isinstance(getattr(b, "text", None), str)), "")


def make_study_list(
    *,
    client: Any,
    model: str,
    job_title: str,
    company: str,
    description: str,
    resume: str,
    max_tokens: int = 4096,
) -> StudyResult:
    """Ask Claude for the study list; one corrective retry on bad output."""
    user = build_user_prompt(
        job_title=job_title, company=company, description=description, resume=resume
    )
    msg = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=SYSTEM,
        messages=[{"role": "user", "content": user}],
    )
    in_tok = int(msg.usage.input_tokens)
    out_tok = int(msg.usage.output_tokens)
    text = _reply_text(msg)
    try:
        items = parse_study_output(text)
    except StudyParseError:
        logger.warning("study list: first parse failed, retrying with corrective prompt")
        # The API rejects an empty assistant turn, so fold the correction into
        # one user turn when the first reply had no text.
        messages: list[dict[str, str]] = (
            [
                {"role": "user", "content": user},
                {"role": "assistant", "content": text},
                {"role": "user", "content": _CORRECTIVE},
            ]
            if text.strip()
            else [{"role": "user", "content": f"{user}\n\n{_CORRECTIVE}"}]
        )
        msg2 = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=SYSTEM + "\n" + _CORRECTIVE,
            messages=messages,
        )
        in_tok += int(msg2.usage.input_tokens)
        out_tok += int(msg2.usage.output_tokens)
        items = parse_study_output(_reply_text(msg2))
    return StudyResult(
        items=_mark_unverified(items, resume),
        model=model,
        cost_usd=estimate_cost(input_tokens=in_tok, output_tokens=out_tok),
        tokens_in=in_tok,
        tokens_out=out_tok,
    )


def resume_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def is_stale(saved: SavedStudyList, resume_path: Path) -> bool:
    """True when the resume on disk is not the one the list was made from."""
    if not resume_path.exists():
        return True
    return saved.resume_hash != resume_hash(resume_path.read_text())


def load_study_list(db_path: Path, job_id: int) -> SavedStudyList | None:
    # Older profile databases may predate the study_lists table.
    store_db.migrate(db_path)
    with store_db.connect(db_path) as conn:
        row = conn.execute(
            "SELECT items_json, model, resume_hash, created_at FROM study_lists WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    if row is None:
        return None
    return SavedStudyList(
        items=_ITEMS.validate_json(row[0]), model=row[1], resume_hash=row[2], created_at=row[3]
    )


def run_study(
    db_path: Path, job_id: int, *, resume_path: Path, client: Any, model: str
) -> SavedStudyList:
    """Make, save (replacing any earlier list) and return a job's study list."""
    with recorded_run(db_path, "study") as rec:
        rec(f"study: job {job_id}")
        job = next((j for j in store_db.list_jobs(db_path) if j.id == job_id), None)
        if job is None:
            raise ValueError(f"job {job_id} not found")
        resume = resume_path.read_text()
        result = make_study_list(
            client=client,
            model=model,
            job_title=job.title,
            company=job.company,
            description=job.description_md or "",
            resume=resume,
        )
        saved = SavedStudyList(
            items=result.items,
            model=result.model,
            resume_hash=resume_hash(resume),
            created_at=store_db._utc_iso(datetime.now(UTC)),
        )
        with store_db.connect(db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO study_lists "
                "(job_id, items_json, model, resume_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    job_id,
                    _ITEMS.dump_json(saved.items).decode(),
                    saved.model,
                    saved.resume_hash,
                    saved.created_at,
                ),
            )
        store_db.log_event(
            db_path,
            job_id=job_id,
            type="study.complete",
            payload={"model": result.model, "items": len(result.items)},
            cost_usd=result.cost_usd,
            tokens=result.tokens_in + result.tokens_out,
        )
        rec.summary = (
            f"study list for job {job_id}: {len(result.items)} items (${result.cost_usd:.4f})"
        )
    return saved
