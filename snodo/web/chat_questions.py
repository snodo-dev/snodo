"""Transient store for operator questions shared with the snodo MCP server.

The chat page and the snodo MCP server meet through small JSON files under the
project's git-ignored ``.snodo/questions`` directory: one question record per
pending question and one answer record once the operator has answered it. The
files are transient internal state, not protocol state. No routes are added
here.

Question ids are deliberately narrow, every path is built only after the id
passes that pattern, symlinks are refused or not followed, and the public
functions return records or fixed result strings rather than paths or
exception text.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any

#: A question id is 8 to 64 letters, digits, underscores or hyphens.
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,64}")

#: Maximum size of a question record read from disk.
MAX_QUESTION_BYTES = 65_536

#: Maximum size of one answer string, in characters.
MAX_ANSWER_CHARS = 8_192

#: Maximum size of a serialized answer record, in bytes.
MAX_ANSWER_BYTES = 65_536


def _questions_dir(project_root: str | Path) -> Path | None:
    """Return the safe questions directory for a project, or ``None``."""
    try:
        root = Path(project_root).resolve()
        snodo_dir = root / ".snodo"
        questions_dir = snodo_dir / "questions"
        if snodo_dir.is_symlink() or questions_dir.is_symlink():
            return None
        if questions_dir.exists():
            if not questions_dir.is_dir():
                return None
            resolved = questions_dir.resolve()
            if resolved != questions_dir or not resolved.is_relative_to(root):
                return None
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    return questions_dir


def _exists_no_follow(path: Path) -> bool:
    """Return whether an entry exists without following a final symlink."""
    try:
        os.lstat(path)
    except OSError:
        return False
    return True


def _is_number(value: Any) -> bool:
    """Return whether a value is a finite JSON number (not a bool)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _valid_questions(value: Any) -> bool:
    """Return whether a question record's ``questions`` field has the shape."""
    if not isinstance(value, list):
        return False
    for item in value:
        if not isinstance(item, dict):
            return False
        if not isinstance(item.get("question"), str):
            return False
        if "header" in item and not isinstance(item["header"], str):
            return False
        if "multiple" in item and not isinstance(item["multiple"], bool):
            return False
        if "options" in item:
            options = item["options"]
            if not isinstance(options, list):
                return False
            for option in options:
                if not isinstance(option, dict):
                    return False
                if not isinstance(option.get("label"), str):
                    return False
                if "description" in option and not isinstance(option["description"], str):
                    return False
    return True


def _valid_question_record(record: Any, expected_id: str) -> bool:
    """Return whether a parsed question record matches the agreed shape."""
    if not isinstance(record, dict):
        return False
    question_id = record.get("id")
    if not isinstance(question_id, str) or question_id != expected_id:
        return False
    if ID_PATTERN.fullmatch(question_id) is None:
        return False
    if not _is_number(record.get("created")):
        return False
    return _valid_questions(record.get("questions"))


def _read_json_file(path: Path, max_bytes: int) -> Any | None:
    """Read one bounded regular JSON file without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            return None
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            data = stream.read(max_bytes + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(data) > max_bytes:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return None


def _valid_answer_shape(answers: Any, declined: bool, count: int | None) -> bool:
    """Return whether answers and the declined flag have the agreed shape."""
    if not isinstance(declined, bool):
        return False
    if declined:
        return isinstance(answers, list) and len(answers) == 0
    if not isinstance(answers, list):
        return False
    for item in answers:
        if not isinstance(item, list):
            return False
        for answer in item:
            if not isinstance(answer, str) or len(answer) > MAX_ANSWER_CHARS:
                return False
    if count is not None and len(answers) != count:
        return False
    return True


def _serialize_answer(question_id: str, answers: list[list[str]], declined: bool) -> bytes | None:
    """Return the bounded compact UTF-8 bytes for an answer record."""
    record = {"id": question_id, "answers": answers, "declined": declined}
    try:
        text = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        data = text.encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        return None
    if len(data) > MAX_ANSWER_BYTES:
        return None
    return data


def _write_atomic(directory: Path, target: Path, data: bytes) -> bool:
    """Write bytes through a same-directory temporary file and rename."""
    temporary: str | None = None
    try:
        fd, temporary = tempfile.mkstemp(
            dir=str(directory), prefix=f".{target.name}.", suffix=".tmp"
        )
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if _exists_no_follow(target):
            return False
        os.replace(temporary, target)
        temporary = None
        return True
    except OSError:
        return False
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def pending_questions(project_root: str | Path) -> list[dict[str, Any]]:
    """Return unanswered, well-formed question records, oldest first.

    Malformed, oversized, symlinked and already answered entries are skipped
    silently. A missing or refused questions directory returns an empty list.
    """
    questions_dir = _questions_dir(project_root)
    if questions_dir is None:
        return []
    try:
        if questions_dir.is_symlink() or not questions_dir.is_dir():
            return []
        entries = list(os.scandir(questions_dir))
    except OSError:
        return []

    records: list[dict[str, Any]] = []
    for entry in entries:
        name = entry.name
        if not name.endswith(".json") or name.endswith(".answer.json"):
            continue
        question_id = name[:-5]
        if ID_PATTERN.fullmatch(question_id) is None:
            continue
        try:
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                continue
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_QUESTION_BYTES:
            continue
        record = _read_json_file(questions_dir / name, MAX_QUESTION_BYTES)
        if not _valid_question_record(record, question_id):
            continue
        if _exists_no_follow(questions_dir / f"{question_id}.answer.json"):
            continue
        records.append(record)
    records.sort(key=lambda record: (record["created"], record["id"]))
    return records


def answer_question(
    project_root: str | Path,
    question_id: str,
    answers: Any,
    declined: bool = False,
) -> str:
    """Record the first answer for one pending question.

    Returns ``"ok"``, ``"invalid"``, ``"unknown"`` or ``"answered"`` and never
    returns paths or exception text. Validation runs before any answer file is
    written, and an answer is written only for an existing valid question.
    """
    if not isinstance(question_id, str) or ID_PATTERN.fullmatch(question_id) is None:
        return "invalid"
    if not isinstance(declined, bool):
        return "invalid"
    if not _valid_answer_shape(answers, declined, None):
        return "invalid"

    questions_dir = _questions_dir(project_root)
    if questions_dir is None:
        return "unknown"
    try:
        if questions_dir.is_symlink() or not questions_dir.is_dir():
            return "unknown"
    except OSError:
        return "unknown"

    question_path = questions_dir / f"{question_id}.json"
    record = _read_json_file(question_path, MAX_QUESTION_BYTES)
    if not _valid_question_record(record, question_id):
        return "unknown"

    answer_path = questions_dir / f"{question_id}.answer.json"
    if _exists_no_follow(answer_path):
        return "answered"

    count = len(record["questions"])
    if not _valid_answer_shape(answers, declined, count):
        return "invalid"
    data = _serialize_answer(question_id, answers, declined)
    if data is None:
        return "invalid"
    if not _write_atomic(questions_dir, answer_path, data):
        return "answered" if _exists_no_follow(answer_path) else "invalid"
    return "ok"


# Common descriptive aliases for callers pairing the two operations.
list_pending_questions = pending_questions
load_pending_questions = pending_questions
record_answer = answer_question
submit_answer = answer_question
write_answer = answer_question
