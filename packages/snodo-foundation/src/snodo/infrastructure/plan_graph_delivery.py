"""Delivery facts for one plan-graph task, read from the audit log tail.

The log is a hash-chained sequence of JSON lines; only its bounded tail is
examined because it can be large and rotates weekly. The reader is read-only:
it never appends to, locks or repairs the log.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

#: Maximum number of bytes read from the end of the audit log.
_TAIL_BYTES = 2 * 1024 * 1024

_PASS_WARN_BLOCKER = {"pass", "warn", "blocker"}


def _empty() -> dict:
    return {"merge_sha": None, "coder": None, "outcomes": {}}


def _string_or_none(value):
    return value if isinstance(value, str) and value else None


def _outcomes_from(results) -> dict:
    outcomes = {}
    if not isinstance(results, list):
        return outcomes
    for item in results:
        if not isinstance(item, dict):
            continue
        validator_id = _string_or_none(item.get("validator_id"))
        severity = item.get("severity")
        if validator_id is None or not isinstance(severity, str):
            continue
        if severity in _PASS_WARN_BLOCKER:
            outcomes[validator_id] = severity
    return outcomes


def _tail_lines(path: Path):
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        start = max(0, size - _TAIL_BYTES)
        stream.seek(start)
        raw = stream.read(_TAIL_BYTES)
    if start > 0:
        newline = raw.find(b"\n")
        if newline == -1:
            return []
        raw = raw[newline + 1:]
    return raw.splitlines()


def delivery_for_task(project_root, plan_name, task_ref):
    """Return merge, coder and validator-outcome facts for one task.

    Matches events by ``task_ref``; when the event carries a ``plan_name`` it
    must also match *plan_name*. Each fact comes from the newest matching
    event in log order; outcomes prefer the newest ``post_execute`` validate
    event over earlier phases. Any read or parse failure yields empty values.
    """
    result = _empty()
    try:
        path = Path(project_root) / ".snodo" / "audit.log"
        merge_sha = None
        coder = None
        latest_outcomes = None
        latest_post_outcomes = None

        for line in _tail_lines(path):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (ValueError, UnicodeDecodeError, TypeError):
                continue
            if not isinstance(event, dict):
                continue
            event_type = event.get("event_type")
            data = event.get("data")
            if not isinstance(event_type, str) or not isinstance(data, dict):
                continue
            if data.get("task_ref") != task_ref:
                continue
            event_plan = data.get("plan_name")
            if event_plan is not None and event_plan != plan_name:
                continue

            if event_type == "task_merged":
                merge_sha = _string_or_none(data.get("merge_sha"))
            elif event_type == "dispatch":
                coder = {
                    "name": _string_or_none(data.get("coder")),
                    "model": _string_or_none(data.get("coder_model")),
                }
            elif event_type == "validate":
                outcomes = _outcomes_from(data.get("results"))
                latest_outcomes = outcomes
                if data.get("phase") == "post_execute":
                    latest_post_outcomes = outcomes

        result["merge_sha"] = merge_sha
        result["coder"] = coder
        result["outcomes"] = (
            latest_post_outcomes
            if latest_post_outcomes is not None
            else (latest_outcomes if latest_outcomes is not None else {})
        )
    except Exception:
        return _empty()
    return result
