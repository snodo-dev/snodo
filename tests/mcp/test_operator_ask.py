"""Rendezvous tests for the blocking operator question module."""

import asyncio
import json
import os
import re

import pytest

from snodo.mcp.operator_ask import ask_operator, questions_dir

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _entries(root):
    directory = questions_dir(root)
    if not directory.exists():
        return []
    return sorted(path.name for path in directory.iterdir())


async def _wait_for_question_file(root, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        directory = questions_dir(root)
        if directory.exists():
            for path in directory.iterdir():
                if path.name.endswith(".json") and not path.name.endswith(
                    ".answer.json"
                ):
                    return path
        await asyncio.sleep(0.005)
    raise AssertionError("question record was not written")


def _write_answer(directory, question_id, answers, declined=False):
    record = {"id": question_id, "answers": answers, "declined": declined}
    temp = directory / f".{question_id}.answer.tmp"
    temp.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temp, directory / f"{question_id}.answer.json")


def test_answer_written_while_waiting_returns_json_text(tmp_path):
    questions = [
        {
            "question": "Pick a color?",
            "header": "Color",
            "options": [{"label": "Red"}, {"label": "Blue"}],
        },
        {"question": "Notes?"},
    ]

    async def scenario():
        task = asyncio.create_task(
            ask_operator(tmp_path, questions, timeout=2, poll_interval=0.01)
        )
        path = await _wait_for_question_file(tmp_path)
        record = json.loads(path.read_text(encoding="utf-8"))
        await asyncio.sleep(0.02)
        _write_answer(
            questions_dir(tmp_path), record["id"], [["Blue"], ["looks good"]]
        )
        return await task

    result = asyncio.run(scenario())
    assert json.loads(result) == {"answers": [["Blue"], ["looks good"]]}
    assert _entries(tmp_path) == []


def test_declined_answer_returns_declined_sentence(tmp_path):
    async def scenario():
        task = asyncio.create_task(
            ask_operator(
                tmp_path, [{"question": "Continue?"}], timeout=2, poll_interval=0.01
            )
        )
        path = await _wait_for_question_file(tmp_path)
        record = json.loads(path.read_text(encoding="utf-8"))
        _write_answer(questions_dir(tmp_path), record["id"], [], declined=True)
        return await task

    result = asyncio.run(scenario())
    assert result == "The user declined to answer."
    assert _entries(tmp_path) == []


def test_timeout_returns_no_answer_sentence_and_cleans_up(tmp_path):
    result = asyncio.run(
        ask_operator(
            tmp_path, [{"question": "Anyone there?"}], timeout=0.05, poll_interval=0.01
        )
    )
    assert result == "No answer arrived within 0.05 seconds."
    assert _entries(tmp_path) == []


@pytest.mark.parametrize(
    ("label", "questions"),
    [
        ("empty", []),
        ("not_a_list", "nope"),
        ("not_an_object", ["nope"]),
        ("empty_text", [{"question": ""}]),
        ("blank_text", [{"question": "   "}]),
        ("long_text", [{"question": "x" * 2001}]),
        ("too_many", [{"question": f"Q{i}"} for i in range(21)]),
        (
            "too_many_options",
            [{"question": "Q", "options": [{"label": f"O{i}"} for i in range(21)]}],
        ),
        ("options_not_list", [{"question": "Q", "options": "yes"}]),
        ("empty_label", [{"question": "Q", "options": [{"label": ""}]}]),
        ("long_header", [{"question": "Q", "header": "h" * 2001}]),
        (
            "long_description",
            [{"question": "Q", "options": [{"label": "A", "description": "d" * 2001}]}],
        ),
        ("multiple_not_bool", [{"question": "Q", "multiple": "yes"}]),
    ],
)
def test_invalid_questions_raise_value_error_and_write_nothing(
    tmp_path, label, questions
):
    with pytest.raises(ValueError):
        asyncio.run(
            ask_operator(tmp_path, questions, timeout=1, poll_interval=0.01)
        )
    assert not questions_dir(tmp_path).exists()
    assert not (tmp_path / ".snodo").exists()


def test_cancelling_wait_leaves_no_records(tmp_path):
    async def scenario():
        task = asyncio.create_task(
            ask_operator(
                tmp_path, [{"question": "Wait forever?"}], timeout=10, poll_interval=0.01
            )
        )
        await _wait_for_question_file(tmp_path)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert _entries(tmp_path) == []


def test_written_question_record_has_agreed_fields(tmp_path):
    questions = [
        {
            "question": "Which colors?",
            "header": "Colors",
            "options": [
                {"label": "Red", "description": "Warm"},
                {"label": "Blue"},
            ],
            "multiple": True,
        }
    ]

    async def scenario():
        task = asyncio.create_task(
            ask_operator(tmp_path, questions, timeout=2, poll_interval=0.01)
        )
        path = await _wait_for_question_file(tmp_path)
        record = json.loads(path.read_text(encoding="utf-8"))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return path.name, record

    filename, record = asyncio.run(scenario())
    question_id = record["id"]
    assert filename == f"{question_id}.json"
    assert ID_PATTERN.fullmatch(question_id)
    assert question_id.startswith("q_")
    assert isinstance(record["created"], (int, float))
    assert record["questions"] == questions
    assert set(record) == {"id", "created", "questions"}
    assert _entries(tmp_path) == []


def test_oversized_answer_record_is_refused(tmp_path):
    async def scenario():
        task = asyncio.create_task(
            ask_operator(
                tmp_path, [{"question": "Big answer?"}], timeout=0.08, poll_interval=0.01
            )
        )
        path = await _wait_for_question_file(tmp_path)
        record = json.loads(path.read_text(encoding="utf-8"))
        _write_answer(
            questions_dir(tmp_path), record["id"], [["x" * (64 * 1024 + 100)]]
        )
        return await task

    result = asyncio.run(scenario())
    assert result == "No answer arrived within 0.08 seconds."
    assert _entries(tmp_path) == []


def test_answer_symlink_is_ignored_and_target_is_untouched(tmp_path):
    outside = tmp_path / "outside-answer.json"
    payload = ""

    async def scenario():
        nonlocal payload
        task = asyncio.create_task(
            ask_operator(
                tmp_path, [{"question": "Link?"}], timeout=0.08, poll_interval=0.01
            )
        )
        path = await _wait_for_question_file(tmp_path)
        record = json.loads(path.read_text(encoding="utf-8"))
        payload = json.dumps(
            {"id": record["id"], "answers": [["via link"]], "declined": False}
        )
        outside.write_text(payload, encoding="utf-8")
        (questions_dir(tmp_path) / f"{record['id']}.answer.json").symlink_to(outside)
        return await task

    result = asyncio.run(scenario())
    assert result == "No answer arrived within 0.08 seconds."
    assert outside.read_text(encoding="utf-8") == payload
    assert _entries(tmp_path) == []


def test_questions_directory_symlink_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / ".snodo").mkdir()
    (tmp_path / ".snodo" / "questions").symlink_to(outside)

    with pytest.raises(OSError):
        asyncio.run(
            ask_operator(
                tmp_path, [{"question": "Escape?"}], timeout=1, poll_interval=0.01
            )
        )
    assert list(outside.iterdir()) == []
