"""Tests for reading a model answer into findings."""

import pytest

from snodo.review.findings import Answer, Finding, parse_answer, parse_line


def test_normal_answer_becomes_findings():
    answer = parse_answer(
        '{"findings": [{"file": "snodo/a.py", "line": 12, '
        '"wrong": "The guard is skipped.", '
        '"effect": "A bad value reaches the store."}]}'
    )

    assert answer.readable is True
    assert answer.text.startswith('{"findings"')
    assert list(answer) == answer.findings
    assert answer == [
        Finding(
            file="snodo/a.py",
            line=12,
            wrong="The guard is skipped.",
            effect="A bad value reaches the store.",
        )
    ]


def test_answer_inside_a_code_block_is_read():
    answer = parse_answer(
        "```json\n"
        '{"findings": [{"file": "snodo/a.py", "line": 4, '
        '"wrong": "Missing test.", "effect": "A regression passes."}]}\n'
        "```"
    )

    assert answer.readable is True
    assert len(answer) == 1
    assert answer[0].file == "snodo/a.py"
    assert answer[0].line == 4


def test_answer_with_text_around_it_is_read():
    answer = parse_answer(
        "Here is what I found after reading the code.\n\n"
        '[{"file": "snodo/a.py", "line": 7, "wrong": "Wrong branch.", '
        '"effect": "The wrong branch runs."}]\n\n'
        "That is all."
    )

    assert answer.readable is True
    assert answer == [
        Finding(
            file="snodo/a.py",
            line=7,
            wrong="Wrong branch.",
            effect="The wrong branch runs.",
        )
    ]


def test_no_findings_is_readable_and_empty():
    for text in ("Nothing found.", "No findings.", '{"findings": []}', "```\nNo issues found.\n```"):
        answer = parse_answer(text)
        assert answer.readable is True
        assert answer.findings == []
        assert answer == []


def test_broken_answer_is_kept_as_text_and_is_not_nothing_found():
    broken = '{"findings": [{"file": "snodo/a.py", '
    answer = parse_answer(broken)

    assert answer.readable is False
    assert answer.findings == []
    assert answer.text == broken
    assert answer.reason == "answer could not be read"


def test_empty_answer_is_not_readable():
    answer = parse_answer("   \n\t ")

    assert answer.readable is False
    assert answer.findings == []
    assert answer.text == "   \n\t "


def test_line_that_is_no_number_becomes_none():
    answer = parse_answer(
        '{"findings": [{"file": "snodo/a.py", "line": "somewhere", '
        '"wrong": "Wrong thing.", "effect": "Bad outcome."}]}'
    )

    assert answer.readable is True
    assert len(answer) == 1
    assert answer[0].line is None
    assert answer[0].wrong == "Wrong thing."
    assert answer[0].effect == "Bad outcome."


def test_line_number_accepts_numeric_string_and_rejects_other_values():
    assert parse_line("42") == 42
    assert parse_line(7) == 7
    assert parse_line("4a") is None
    assert parse_line("") is None
    assert parse_line(None) is None
    assert parse_line(True) is None
    assert parse_line(-2) is None
    assert parse_line(3.0) == 3


def test_labeled_text_answer_is_also_read():
    answer = parse_answer(
        "Findings:\n"
        "- file: snodo/b.py\n"
        "  line: twelve\n"
        "  wrong: The rule is broken.\n"
        "  effect: The invariant does not hold.\n"
    )

    assert answer.readable is True
    assert answer == [
        Finding(
            file="snodo/b.py",
            line=None,
            wrong="The rule is broken.",
            effect="The invariant does not hold.",
        )
    ]


def test_finding_has_no_grade_and_to_dict_has_the_four_fields():
    finding = Finding(file="a.py", line=2, wrong="Wrong.", effect="Broken.")
    assert finding.to_dict() == {
        "file": "a.py",
        "line": 2,
        "wrong": "Wrong.",
        "effect": "Broken.",
    }
    assert finding.file == "a.py"
    assert finding.line == 2
    assert finding.wrong == "Wrong."
    assert finding.effect == "Broken."
    assert not hasattr(finding, "grade")
    assert not hasattr(finding, "path")
    assert not hasattr(finding, "problem")
    assert not hasattr(finding, "impact")
    with pytest.raises(TypeError):
        Finding(path="a.py", line=2, problem="Wrong.", impact="Broken.")


def test_model_json_field_aliases_are_accepted_and_answer_to_dict():
    answer = parse_answer(
        '{"findings": [{"path": "a.py", "line": 1, "problem": "Bad.", "impact": "Breaks."}]}'
    )
    assert answer == [Finding("a.py", 1, "Bad.", "Breaks.")]
    assert answer.to_dict() == {
        "readable": True,
        "findings": [{"file": "a.py", "line": 1, "wrong": "Bad.", "effect": "Breaks."}],
        "text": answer.text,
    }
    assert isinstance(answer, Answer)
    assert not hasattr(answer, "raw_text")
    assert not hasattr(answer, "unreadable")
    assert not hasattr(answer, "ok")
