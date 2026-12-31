"""Read small job summaries, reusing unchanged results across calls.

A project can hold thousands of job folders, and one page may inspect the
same job several times. Each folder holds a task record and a state record,
together often far larger than the few values a listing needs. Parsing is
expensive, so a successful read is kept beside the identity of both files
(modification time in nanoseconds, size and inode). A later call whose stat
matches for both files is answered without opening either file. Failures are
never kept, and every caller receives its own copy so that one caller's edits
cannot leak into the next.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from collections import OrderedDict
from typing import Any

MAX_CACHED_JOBS = 20_000

_TASK_KEYS = (
    "task_id",
    "retry_task_id",
    "plan_name",
    "task_plan",
    "queue_run",
    "queues",
)
_STATE_KEYS = (
    "status",
    "created_at",
    "started_at",
    "completed_at",
    "exit_code",
    "job_type",
)

_cache: OrderedDict[
    str,
    tuple[tuple[tuple[int, int, int], tuple[int, int, int]], dict[str, Any]],
] = OrderedDict()
_lock = threading.Lock()


def _file_signature(path: str) -> tuple[int, int, int]:
    stat = os.stat(path)
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def _read_json_object(path: str) -> dict[str, Any] | None:
    with open(path, "rb") as handle:
        raw = handle.read()
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        return None
    return parsed


def _forget(key: str) -> None:
    with _lock:
        _cache.pop(key, None)


def _signature(job_dir: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    return (
        _file_signature(os.path.join(job_dir, "task.json")),
        _file_signature(os.path.join(job_dir, "state.json")),
    )


def read_job_summary(job_dir: str | os.PathLike[str]) -> dict[str, Any] | None:
    """Return a small summary of a job folder, or None when unreadable."""
    try:
        key = os.fspath(job_dir)
    except TypeError:
        return None

    try:
        signature = _signature(key)
    except OSError:
        _forget(key)
        return None

    with _lock:
        cached = _cache.get(key)
        if cached is not None and cached[0] == signature:
            _cache.move_to_end(key)
            return copy.deepcopy(cached[1])

    try:
        task = _read_json_object(os.path.join(key, "task.json"))
        state = _read_json_object(os.path.join(key, "state.json"))
    except (OSError, UnicodeError, ValueError):
        task = state = None

    if task is None or state is None:
        _forget(key)
        return None

    halt = state.get("halt")
    halt_type = halt.get("halt_type") if isinstance(halt, dict) else None
    if halt_type is None:
        halt_type = state.get("halt_type")

    summary: dict[str, Any] = {name: task.get(name) for name in _TASK_KEYS}
    summary["task_job_type"] = task.get("job_type")
    summary.update({name: state.get(name) for name in _STATE_KEYS})
    summary["halt_type"] = halt_type

    try:
        after = _signature(key)
    except OSError:
        _forget(key)
        return None
    if after != signature:
        _forget(key)
        return copy.deepcopy(summary)

    with _lock:
        _cache[key] = (signature, summary)
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHED_JOBS:
            _cache.popitem(last=False)

    return copy.deepcopy(summary)
