import json
from unittest.mock import MagicMock

import pytest

from shortlist.ranker.llm_rerank import estimate_cost
from shortlist.study import (
    SYSTEM,
    StudyItem,
    StudyParseError,
    StudyTruncatedError,
    build_user_prompt,
    make_study_list,
    parse_study_output,
    resume_hash,
)

VALID = [
    {
        "requirement": "PACS administration",
        "status": "have",
        "evidence": "Managed PACS worklists for 3 sites",
        "study": "",
    },
    {
        "requirement": "Workflow analysis",
        "status": "reframe",
        "evidence": "Cut MRI scan backlog by reordering protocols",
        "study": "",
    },
    {
        "requirement": "HL7 interfaces",
        "status": "learn",
        "evidence": "",
        "study": "HL7 v2 message basics (ADT, ORM, ORU)",
    },
]


def _fake_msg(
    text: str, in_tok: int = 1000, out_tok: int = 400, stop_reason: str = "end_turn"
) -> MagicMock:
    msg = MagicMock()
    msg.content = [MagicMock(text=text)]
    msg.stop_reason = stop_reason
    msg.usage.input_tokens = in_tok
    msg.usage.output_tokens = out_tok
    return msg


def test_parse_valid_items() -> None:
    items = parse_study_output(json.dumps(VALID))
    assert [i.status for i in items] == ["have", "reframe", "learn"]
    assert items[2].study.startswith("HL7 v2")


def test_parse_tolerates_markdown_fences() -> None:
    items = parse_study_output("```json\n" + json.dumps(VALID) + "\n```")
    assert len(items) == 3


def test_parse_rejects_non_json() -> None:
    with pytest.raises(StudyParseError, match="no JSON array"):
        parse_study_output("Sorry, I cannot help with that.")


def test_parse_rejects_broken_json() -> None:
    with pytest.raises(StudyParseError, match="invalid JSON"):
        parse_study_output('[{"requirement": "x", "status": ]')


def test_parse_rejects_unknown_status() -> None:
    bad = [{"requirement": "x", "status": "maybe", "evidence": "", "study": ""}]
    with pytest.raises(StudyParseError):
        parse_study_output(json.dumps(bad))


def test_parse_rejects_have_without_evidence() -> None:
    bad = [{"requirement": "x", "status": "have", "evidence": " ", "study": ""}]
    with pytest.raises(StudyParseError, match="evidence"):
        parse_study_output(json.dumps(bad))


def test_parse_rejects_learn_without_study_pointer() -> None:
    bad = [{"requirement": "x", "status": "learn", "evidence": "", "study": ""}]
    with pytest.raises(StudyParseError, match="study"):
        parse_study_output(json.dumps(bad))


def test_prompt_forbids_inventing_experience() -> None:
    assert "never invent" in SYSTEM.lower()
    assert "quote" in SYSTEM.lower()


def test_user_prompt_includes_job_and_resume() -> None:
    text = build_user_prompt(
        job_title="Imaging IT Analyst",
        company="Northside",
        description="Support PACS.",
        resume="MRI technologist.",
    )
    assert "Imaging IT Analyst" in text
    assert "Northside" in text
    assert "Support PACS." in text
    assert "MRI technologist." in text


def test_make_study_list_returns_items_and_cost() -> None:
    client = MagicMock()
    client.messages.create.return_value = _fake_msg(json.dumps(VALID), 1000, 400)
    result = make_study_list(
        client=client,
        model="claude-haiku-4-5-20251001",
        job_title="Imaging IT Analyst",
        company="Northside",
        description="Support PACS.",
        resume="MRI technologist.",
    )
    assert len(result.items) == 3
    assert result.model == "claude-haiku-4-5-20251001"
    assert result.tokens_in == 1000
    assert result.tokens_out == 400
    assert result.cost_usd == pytest.approx(estimate_cost(input_tokens=1000, output_tokens=400))
    kwargs = client.messages.create.call_args.kwargs
    assert kwargs["model"] == "claude-haiku-4-5-20251001"
    assert kwargs["system"] == SYSTEM


def test_make_study_list_retries_once_on_malformed_output() -> None:
    client = MagicMock()
    client.messages.create.side_effect = [
        _fake_msg("not json", 100, 10),
        _fake_msg(json.dumps(VALID), 200, 20),
    ]
    result = make_study_list(
        client=client, model="m", job_title="t", company="c", description="d", resume="r"
    )
    assert len(result.items) == 3
    assert result.tokens_in == 300
    assert result.tokens_out == 30
    assert client.messages.create.call_count == 2


def test_make_study_list_raises_when_retry_also_malformed() -> None:
    client = MagicMock()
    client.messages.create.return_value = _fake_msg("still not json")
    with pytest.raises(StudyParseError):
        make_study_list(
            client=client, model="m", job_title="t", company="c", description="d", resume="r"
        )


def test_resume_hash_is_stable_and_content_sensitive() -> None:
    assert resume_hash("abc") == resume_hash("abc")
    assert resume_hash("abc") != resume_hash("abd")


def _make(client: MagicMock, resume: str = "r") -> list[StudyItem]:
    return make_study_list(
        client=client, model="m", job_title="t", company="c", description="d", resume=resume
    ).items


def test_empty_content_is_retried_without_an_empty_assistant_turn() -> None:
    empty = _fake_msg("")
    empty.content = []
    client = MagicMock()
    client.messages.create.side_effect = [empty, _fake_msg(json.dumps(VALID))]
    assert len(_make(client)) == 3
    retry = client.messages.create.call_args_list[1].kwargs["messages"]
    assert [m["role"] for m in retry] == ["user"]
    assert all(m["content"] for m in retry)


def test_non_text_block_is_skipped() -> None:
    msg = _fake_msg(json.dumps(VALID))
    msg.content = [MagicMock(spec=["type"]), *msg.content]
    client = MagicMock()
    client.messages.create.return_value = msg
    assert len(_make(client)) == 3
    assert client.messages.create.call_count == 1


def test_truncated_output_raises_without_a_second_paid_call() -> None:
    client = MagicMock()
    client.messages.create.return_value = _fake_msg('[{"requirement": "x', stop_reason="max_tokens")
    with pytest.raises(StudyTruncatedError, match="max_tokens"):
        _make(client)
    assert client.messages.create.call_count == 1


def test_have_evidence_is_checked_against_the_resume() -> None:
    items = [
        {"requirement": "a", "status": "have", "evidence": "Managed  PACS\nworklists"},
        {"requirement": "b", "status": "have", "evidence": "Led a team of 40"},
        {"requirement": "c", "status": "reframe", "evidence": "Not in resume, reworded"},
    ]
    client = MagicMock()
    client.messages.create.return_value = _fake_msg(json.dumps(items))
    result = _make(client, resume="MANAGED pacs worklists for 3 sites.")
    assert [i.verified for i in result] == [True, False, True]
