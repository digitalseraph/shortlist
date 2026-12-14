"""Job flags: things worth knowing before applying, read from the posting text."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from shortlist.job_flags import job_flags
from shortlist.models import Job

PIEDMONT = (
    "The Application Coordinator is expected to be on-call periodically on a 24/7 basis "
    "to provide tier III level support. The Application Coordinator is responsible for "
    "obtaining the appropriate Epic certification."
)


def _job(description: str, title: str = "Application Coordinator") -> Job:
    return Job(
        id=1,
        source="workday",
        external_id="1",
        company="Acme Health",
        title=title,
        url="https://example.com/1",  # type: ignore[arg-type]
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
        discovered_at=datetime(2026, 12, 2, tzinfo=UTC),
        description_md=description,
    )


def _keys(description: str, title: str = "Application Coordinator") -> list[str]:
    return [f.key for f in job_flags(_job(description, title))]


def test_piedmont_text_flags_on_call_tier3_and_certification() -> None:
    flags = {f.key: f for f in job_flags(_job(PIEDMONT))}
    assert set(flags) == {"on_call", "tier3", "cert_after_hire"}
    assert flags["on_call"].kind == "caution"
    assert flags["cert_after_hire"].label == "Certification after hire"


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("Participates in the on call rotation.", "on_call"),
        ("Provides 24x7 coverage for clinical systems.", "on_call"),
        ("Serves as Level 3 support for PACS.", "tier3"),
        ("Escalation point for tier 3 issues.", "tier3"),
        ("Must become certified within 6 months of hire.", "cert_after_hire"),
        ("Epic Radiant certification within 90 days is required.", "cert_after_hire"),
        ("Must obtain ARRT (MR) certification.", "cert_after_hire"),
        ("Night shift, 7p to 7a.", "shifts"),
        ("Rotating weekends and holidays required.", "shifts"),
        ("This is a hybrid role, 3 days in office.", "hybrid"),
        ("This position is onsite only.", "onsite_only"),
        ("100% on-site at our Atlanta campus.", "onsite_only"),
        ("This is not a remote position.", "onsite_only"),
        ("Travel required between hospital campuses.", "travel"),
        ("Willingness to travel to regional clinics.", "travel"),
        ("No remote work. Onsite in Atlanta.", "onsite_only"),
        ("Hybrid cloud experience. This is a hybrid role.", "hybrid"),
        ("No travel to clinics. Travel required to conferences.", "travel"),
    ],
)
def test_detects(text: str, key: str) -> None:
    assert key in _keys(text)


def test_travel_label_includes_the_percent() -> None:
    for text in (
        "Up to 25% travel.",
        "Travel up to 25% of the time.",
        "Travel: 25%",
        "25% travel",
        "Travel 25% of the time.",
        "Bonus 10%. Up to 25% travel.",
    ):
        flags = [f for f in job_flags(_job(text)) if f.key == "travel"]
        assert [f.label for f in flags] == ["Travel 25%"], text


@pytest.mark.parametrize(
    "text",
    [
        "Epic certification preferred.",
        "Must hold current ARRT certification.",
        "Level III trauma center in downtown Atlanta.",
        "No travel required.",
        "Day shift, Monday through Friday.",
        "Fully remote. We call it remote-first.",
        "Travel reimbursement for conferences.",
        "No on-call required.",
        "No on-call duties.",
        "Experience with hybrid cloud environments.",
        "There is no remote work restriction.",
        "0% travel.",
        "Some travel to office, bonus 10%.",
        "",
    ],
)
def test_no_flags_for_plain_text(text: str) -> None:
    assert _keys(text, title="Systems Analyst III") == []


def test_title_is_checked_too() -> None:
    assert "hybrid" in _keys("", title="PACS Administrator (Hybrid)")


def test_missing_description_is_fine() -> None:
    job = _job("").model_copy(update={"description_md": None})
    assert job_flags(job) == []


def test_no_travel_only_suppresses_travel_in_its_own_sentence() -> None:
    assert "travel" in _keys("No travel for training. Travel required between campuses.")
    assert "travel" not in _keys("No travel required.")
