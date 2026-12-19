"""Tests for the dashboard's transient pending-question store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from snodo.web.chat_questions import (
    MAX_ANSWER_BYTES,
    MAX_ANSWER_CHARS,
    MAX_QUESTION_BYTES,
    answer_question,
    pending_questions,
)


def _questions_dir(root: Path) -> Path:
    return root / ".snodo" / "questions"


def _write_question(
    root: Path,
    question_id: str,
    *,
    created: float | int = 1_700_000_000,
    questions: list[dict] | None = None,
    raw: str | None = None,
) -> Path:
    directory = _questions_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{question_id}.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
        return path
    record = {
        "id": question_id,
        "created": created,
        "questions": questions
        if questions is not None
        else [
            {
                "question": "Which branch?",
                "header": "Branch",
                "options": [
                    {"label": "main", "description": "The main branch"},
                    {"label": "next"},
                ],
            }
        ],
    }
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def test_pending_returns_oldest_first_and_skips_unusable_records(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_late", created=300)
    _write_question(tmp_path, "question_early", created=100)
    _write_question(tmp_path, "question_mid", created=200)

    # Malformed JSON.
    _write_question(tmp_path, "question_broken", raw="{not json")
    # Wrong shape: missing questions, wrong created type, bad option shape.
    missing = _questions_dir(tmp_path) / "question_missing.json"
    missing.write_text(json.dumps({"id": "question_missing", "created": 1}), encoding="utf-8")
    bad_created = _questions_dir(tmp_path) / "question_created.json"
    bad_created.write_text(
        json.dumps({"id": "question_created", "created": "now", "questions": []}),
        encoding="utf-8",
    )
    _write_question(
        tmp_path,
        "question_option",
        questions=[{"question": "Pick", "options": [{"description": "no label"}]}],
    )
    # Oversized record.
    oversized = _questions_dir(tmp_path) / "question_large.json"
    oversized.write_text(
        json.dumps(
            {
                "id": "question_large",
                "created": 50,
                "questions": [{"question": "x" * (MAX_QUESTION_BYTES + 100)}],
            }
        ),
        encoding="utf-8",
    )
    # Already answered.
    _write_question(tmp_path, "question_done", created=10)
    (_questions_dir(tmp_path) / "question_done.answer.json").write_text(
        json.dumps({"id": "question_done", "answers": [["main"]], "declined": False}),
        encoding="utf-8",
    )

    pending = pending_questions(tmp_path)

    assert [record["id"] for record in pending] == [
        "question_early",
        "question_mid",
        "question_late",
    ]


def test_pending_allows_optional_fields_and_skips_symlinked_files(tmp_path: Path) -> None:
    _write_question(
        tmp_path,
        "question_minimal",
        created=10,
        questions=[{"question": "Proceed?", "multiple": True}],
    )
    outside = tmp_path.parent / f"{tmp_path.name}-outside-question.json"
    outside.write_text(
        json.dumps(
            {"id": "question_link", "created": 1, "questions": [{"question": "Escaped?"}]}
        ),
        encoding="utf-8",
    )
    try:
        (_questions_dir(tmp_path) / "question_link.json").symlink_to(outside)
        assert [r["id"] for r in pending_questions(tmp_path)] == ["question_minimal"]
    finally:
        outside.unlink(missing_ok=True)


def test_valid_answer_writes_the_agreed_record_and_returns_ok(tmp_path: Path) -> None:
    _write_question(
        tmp_path,
        "question_one",
        questions=[
            {"question": "Which branch?"},
            {"question": "Which checks?", "multiple": True},
        ],
    )

    result = answer_question(
        tmp_path,
        "question_one",
        [["main"], ["lint", "tests"]],
        False,
    )

    assert result == "ok"
    answer_path = _questions_dir(tmp_path) / "question_one.answer.json"
    assert json.loads(answer_path.read_text(encoding="utf-8")) == {
        "id": "question_one",
        "answers": [["main"], ["lint", "tests"]],
        "declined": False,
    }
    # No temporary files are left behind.
    assert sorted(p.name for p in _questions_dir(tmp_path).iterdir()) == [
        "question_one.answer.json",
        "question_one.json",
    ]


def test_second_answer_returns_answered_and_keeps_the_first(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_twice")

    assert answer_question(tmp_path, "question_twice", [["first"]], False) == "ok"
    assert answer_question(tmp_path, "question_twice", [["second"]], False) == "answered"

    answer_path = _questions_dir(tmp_path) / "question_twice.answer.json"
    assert json.loads(answer_path.read_text(encoding="utf-8"))["answers"] == [["first"]]


def test_unknown_id_returns_unknown_and_writes_nothing(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_known")
    before = sorted(p.name for p in _questions_dir(tmp_path).iterdir())

    assert answer_question(tmp_path, "question_absent", [["yes"]], False) == "unknown"

    assert sorted(p.name for p in _questions_dir(tmp_path).iterdir()) == before


@pytest.mark.parametrize(
    "bad_id",
    [
        "../escape",
        "a/b/cdef",
        "a\\b\\cdef",
        "abcdef.1",
        "short",
        "x" * 65,
        "",
        "with space",
        "question/one",
    ],
)
def test_ids_outside_the_pattern_return_invalid_and_write_nothing(
    tmp_path: Path, bad_id: str
) -> None:
    _write_question(tmp_path, "question_valid")
    directory = _questions_dir(tmp_path)
    before = sorted(p.name for p in directory.iterdir())

    assert answer_question(tmp_path, bad_id, [["yes"]], False) == "invalid"

    assert sorted(p.name for p in directory.iterdir()) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [".snodo"]


@pytest.mark.parametrize(
    "answers",
    [
        "yes",
        ["yes"],
        [["yes"], "no"],
        [],
        [["yes"], ["too", "many"]],
        [[1]],
        None,
    ],
)
def test_answers_with_the_wrong_shape_return_invalid(
    tmp_path: Path, answers
) -> None:
    _write_question(tmp_path, "question_shape")

    assert answer_question(tmp_path, "question_shape", answers, False) == "invalid"

    assert not (_questions_dir(tmp_path) / "question_shape.answer.json").exists()


def test_declined_must_come_with_empty_answers(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_decline")

    assert answer_question(tmp_path, "question_decline", [["yes"]], True) == "invalid"
    assert not (_questions_dir(tmp_path) / "question_decline.answer.json").exists()


def test_oversized_string_returns_invalid(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_string")

    answers = [["x" * (MAX_ANSWER_CHARS + 1)]]
    assert answer_question(tmp_path, "question_string", answers, False) == "invalid"
    assert not (_questions_dir(tmp_path) / "question_string.answer.json").exists()


def test_oversized_record_returns_invalid(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_record")
    # Each string fits the per-answer cap, but the record exceeds the byte cap.
    answers = [["x" * MAX_ANSWER_CHARS] * (MAX_ANSWER_BYTES // MAX_ANSWER_CHARS + 2)]

    assert answer_question(tmp_path, "question_record", answers, False) == "invalid"
    assert not (_questions_dir(tmp_path) / "question_record.answer.json").exists()


def test_declined_answer_with_empty_answers_returns_ok(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_declined")

    assert answer_question(tmp_path, "question_declined", [], True) == "ok"

    answer_path = _questions_dir(tmp_path) / "question_declined.answer.json"
    assert json.loads(answer_path.read_text(encoding="utf-8")) == {
        "id": "question_declined",
        "answers": [],
        "declined": True,
    }


def test_symlinked_questions_directory_outside_root_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "project"
    outside = tmp_path / "outside"
    (project / ".snodo").mkdir(parents=True)
    outside.mkdir()
    # A valid question outside the project, reachable only through the link.
    (outside / "question_outside.json").write_text(
        json.dumps(
            {
                "id": "question_outside",
                "created": 1,
                "questions": [{"question": "Outside?"}],
            }
        ),
        encoding="utf-8",
    )
    (project / ".snodo" / "questions").symlink_to(outside, target_is_directory=True)

    assert pending_questions(project) == []
    assert answer_question(project, "question_outside", [["yes"]], False) == "unknown"
    assert not (outside / "question_outside.answer.json").exists()
    assert sorted(p.name for p in outside.iterdir()) == ["question_outside.json"]
