"""Blocking operator questions over a file rendezvous in ``.snodo/questions``.

The MCP server writes a question record and waits for the dashboard process to
write an answer record.  The records are transient files, not protocol state.
Nothing here registers an MCP tool; a later task does that.
"""

import asyncio
import json
import math
import os
import re
import secrets
import stat
import time
from pathlib import Path

_MAX_QUESTIONS = 20
_MAX_OPTIONS = 20
_MAX_STRING = 2000
_MAX_ANSWER_BYTES = 64 * 1024

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

DECLINED_TEXT = "The user declined to answer."


def questions_dir(project_root):
    """Return the questions rendezvous directory for *project_root*."""
    return Path(project_root) / ".snodo" / "questions"


def _validate_timing(timeout, poll_interval):
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout < 0
    ):
        raise ValueError("timeout must be a non-negative finite number of seconds")
    if (
        isinstance(poll_interval, bool)
        or not isinstance(poll_interval, (int, float))
        or not math.isfinite(poll_interval)
        or poll_interval <= 0
    ):
        raise ValueError("poll_interval must be a positive finite number of seconds")


def _bounded_string(value, label):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    if len(value) > _MAX_STRING:
        raise ValueError(f"{label} must be at most {_MAX_STRING} characters")
    return value


def _validate_questions(questions):
    if not isinstance(questions, list):
        raise ValueError("questions must be a list")
    if not 1 <= len(questions) <= _MAX_QUESTIONS:
        raise ValueError(f"questions must contain between 1 and {_MAX_QUESTIONS} items")

    normalized = []
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            raise ValueError(f"question {index} must be an object")
        text = question.get("question")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"question {index} must have a non-empty question string")
        _bounded_string(text, f"question {index} text")

        item = {"question": text}
        if "header" in question:
            item["header"] = _bounded_string(
                question["header"], f"question {index} header"
            )
        if "options" in question:
            options = question["options"]
            if not isinstance(options, list):
                raise ValueError(f"question {index} options must be a list")
            if len(options) > _MAX_OPTIONS:
                raise ValueError(
                    f"question {index} must have at most {_MAX_OPTIONS} options"
                )
            clean_options = []
            for option_index, option in enumerate(options, start=1):
                if not isinstance(option, dict):
                    raise ValueError(
                        f"question {index} option {option_index} must be an object"
                    )
                label = option.get("label")
                if not isinstance(label, str) or not label.strip():
                    raise ValueError(
                        f"question {index} option {option_index} must have a non-empty label"
                    )
                _bounded_string(
                    label, f"question {index} option {option_index} label"
                )
                clean_option = {"label": label}
                if "description" in option:
                    clean_option["description"] = _bounded_string(
                        option["description"],
                        f"question {index} option {option_index} description",
                    )
                clean_options.append(clean_option)
            item["options"] = clean_options
        if "multiple" in question:
            if not isinstance(question["multiple"], bool):
                raise ValueError(f"question {index} multiple must be a boolean")
            item["multiple"] = question["multiple"]
        normalized.append(item)
    return normalized


def _ensure_real_directory(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        try:
            os.mkdir(path)
        except FileExistsError:
            pass
        info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"refusing to use non-directory or symlink path: {path}")


def _open_questions_dir(project_root):
    root = Path(project_root)
    snodo_dir = root / ".snodo"
    _ensure_real_directory(snodo_dir)
    directory = snodo_dir / "questions"
    _ensure_real_directory(directory)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    dir_fd = os.open(directory, flags)
    try:
        if not stat.S_ISDIR(os.fstat(dir_fd).st_mode):
            raise OSError(f"questions path is not a directory: {directory}")
    except Exception:
        os.close(dir_fd)
        raise
    return dir_fd


def _atomic_write_json(dir_fd, name, payload):
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    temp_name = f".tmp-{secrets.token_hex(12)}"
    fd = None
    try:
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = os.open(temp_name, flags, 0o600, dir_fd=dir_fd)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.close(fd)
        fd = None
        os.replace(temp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        temp_name = None
    finally:
        if fd is not None:
            os.close(fd)
        if temp_name is not None:
            try:
                os.unlink(temp_name, dir_fd=dir_fd)
            except OSError:
                pass


def _unlink_quietly(dir_fd, name):
    try:
        os.unlink(name, dir_fd=dir_fd)
    except OSError:
        pass


def _read_answer_bytes(dir_fd, name):
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_ANSWER_BYTES:
            return None
        data = bytearray()
        while len(data) < _MAX_ANSWER_BYTES:
            chunk = os.read(fd, _MAX_ANSWER_BYTES - len(data))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) == _MAX_ANSWER_BYTES and os.fstat(fd).st_size > _MAX_ANSWER_BYTES:
            return None
        return bytes(data)
    except OSError:
        return None
    finally:
        os.close(fd)


def _parse_answer(raw, question_id, question_count):
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(record, dict) or record.get("id") != question_id:
        return None
    declined = record.get("declined")
    answers = record.get("answers")
    if not isinstance(declined, bool) or not isinstance(answers, list):
        return None
    if declined:
        if answers:
            return None
        return ("declined", None)
    if len(answers) != question_count:
        return None
    for entry in answers:
        if not isinstance(entry, list) or not all(isinstance(v, str) for v in entry):
            return None
    return ("answers", answers)


def _new_question_id():
    question_id = "q_" + secrets.token_urlsafe(24)
    if not _ID_PATTERN.fullmatch(question_id):
        raise RuntimeError("generated question id does not match the agreed pattern")
    return question_id


async def ask_operator(project_root, questions, timeout=1500, poll_interval=0.5):
    """Ask the operator *questions* and return the answer text for the model.

    The question record is written under ``.snodo/questions`` and an answer
    record written by the dashboard is polled for until *timeout* seconds pass.
    Both records are removed before this function returns, fails, or is
    cancelled.
    """
    normalized = _validate_questions(questions)
    _validate_timing(timeout, poll_interval)

    question_id = _new_question_id()
    question_name = f"{question_id}.json"
    answer_name = f"{question_id}.answer.json"
    record = {
        "id": question_id,
        "created": time.time(),
        "questions": normalized,
    }

    dir_fd = _open_questions_dir(project_root)
    question_written = False
    try:
        _atomic_write_json(dir_fd, question_name, record)
        question_written = True
        deadline = time.monotonic() + timeout
        while True:
            raw = _read_answer_bytes(dir_fd, answer_name)
            if raw is not None:
                parsed = _parse_answer(raw, question_id, len(normalized))
                if parsed is not None:
                    outcome, answers = parsed
                    if outcome == "declined":
                        return DECLINED_TEXT
                    return json.dumps({"answers": answers})
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return f"No answer arrived within {timeout} seconds."
            await asyncio.sleep(min(poll_interval, remaining))
    finally:
        if question_written:
            _unlink_quietly(dir_fd, question_name)
        _unlink_quietly(dir_fd, answer_name)
        os.close(dir_fd)
