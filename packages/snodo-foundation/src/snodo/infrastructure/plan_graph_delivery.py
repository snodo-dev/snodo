"""Delivery facts for one plan-graph task, read from the audit log tails.

The log is a hash-chained sequence of JSON lines; only its bounded tail is
examined because it can be large and rotates weekly. When the active log does
not settle every fact, the tails of the newest rotated archives are read
newest first. The reader is read-only: it never appends to, locks or repairs
the log or its archives.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from snodo.infrastructure.audit_archives import list_audit_archives

#: Maximum number of bytes read from the end of the audit log or an archive.
_TAIL_BYTES = 2 * 1024 * 1024

_PASS_WARN_BLOCKER = {"pass", "warn", "blocker"}


def _empty() -> dict:
    return {"merge_sha": None, "coder": None, "outcomes": {}, "models": {}}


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


def _models_from(results) -> dict:
    models = {}
    if not isinstance(results, list):
        return models
    for item in results:
        if not isinstance(item, dict):
            continue
        validator_id = _string_or_none(item.get("validator_id"))
        if validator_id is None:
            continue
        model = _string_or_none(item.get("model"))
        if model is None and item.get("reused") is True:
            provenance = item.get("cache_provenance")
            if isinstance(provenance, dict):
                question = provenance.get("question")
                if isinstance(question, dict):
                    model = _string_or_none(question.get("model"))
        if model is not None:
            models[validator_id] = model
    return models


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


def _scan_lines(lines, plan_name, task_ref):
    merge_sha = None
    coder = None
    latest_outcomes = None
    latest_post_outcomes = None
    models = {}

    for line in lines:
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
            results = data.get("results")
            outcomes = _outcomes_from(results)
            latest_outcomes = outcomes
            if data.get("phase") == "post_execute":
                latest_post_outcomes = outcomes
            models.update(_models_from(results))

    return merge_sha, coder, latest_outcomes, latest_post_outcomes, models


def delivery_for_task(project_root, plan_name, task_ref):
    """Return merge, coder and validator-outcome facts for one task.

    Matches events by ``task_ref``; when the event carries a ``plan_name`` it
    must also match *plan_name*. Each fact comes from the newest matching
    event, looking in the active log's tail first and then in the tails of the
    newest rotated archives for facts the active tail did not settle. Outcomes
    prefer the newest ``post_execute`` validate event over any other phase,
    across all files read. Any read or parse failure yields the facts found so
    far or empty values.
    """
    result = _empty()
    try:
        path = Path(project_root) / ".snodo" / "audit.log"
        merge_sha = None
        coder = None
        latest_outcomes = None
        latest_post_outcomes = None
        models = {}

        try:
            active_lines = _tail_lines(path)
        except Exception:
            active_lines = []
        merge_sha, coder, latest_outcomes, latest_post_outcomes, models = _scan_lines(
            active_lines, plan_name, task_ref
        )

        if merge_sha is None or coder is None or latest_post_outcomes is None:
            try:
                archives = list_audit_archives(path)
            except Exception:
                archives = []
            for archive in archives:
                try:
                    archive_lines = _tail_lines(archive)
                except Exception:
                    continue
                arch_merge, arch_coder, arch_outcomes, arch_post, arch_models = _scan_lines(
                    archive_lines, plan_name, task_ref
                )
                if merge_sha is None and arch_merge is not None:
                    merge_sha = arch_merge
                if coder is None and arch_coder is not None:
                    coder = arch_coder
                if latest_post_outcomes is None and arch_post is not None:
                    latest_post_outcomes = arch_post
                if latest_outcomes is None and arch_outcomes is not None:
                    latest_outcomes = arch_outcomes
                for validator_id, model in arch_models.items():
                    if validator_id not in models:
                        models[validator_id] = model

        result["merge_sha"] = merge_sha
        result["coder"] = coder
        result["outcomes"] = (
            latest_post_outcomes
            if latest_post_outcomes is not None
            else (latest_outcomes if latest_outcomes is not None else {})
        )
        result["models"] = models
    except Exception:
        return _empty()
    return result
