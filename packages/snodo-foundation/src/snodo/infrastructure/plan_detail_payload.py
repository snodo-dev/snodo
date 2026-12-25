"""Build the cloud plan detail envelope from the dashboard plan detail.

The payload carries the same plan detail the dashboard renders, minus the
machine-local ``now`` block and any project-root path prefixes, bounded to an
ingest-friendly size. The builder is pure: it reads no files, uses no network
or clock, and never mutates the detail it is given.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

PLAN_DETAIL_VERSION = 1
MAX_PAYLOAD_BYTES = 256 * 1024
_FIRST_EVENT_LIMIT = 500
_SECOND_EVENT_LIMIT = 200
_RUNS_PER_TASK_LIMIT = 3


def _strip_root(text: str, root: str) -> str:
    if not root or root not in text:
        return text
    stripped = text.replace(root + "/", "")
    if root in stripped:
        stripped = stripped.replace(root, "")
    return stripped


def _sanitize(value: Any, root: str | None) -> Any:
    if isinstance(value, str):
        return _strip_root(value, root) if root else value
    if isinstance(value, dict):
        return {key: _sanitize(item, root) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, root) for item in value]
    return value


def _envelope(
    detail: dict[str, Any], plan_name: str, intent_ref: str | None, truncated: bool = False
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "detail_version": PLAN_DETAIL_VERSION,
        "plan_name": plan_name,
        "intent_ref": intent_ref,
    }
    if truncated:
        payload["truncated"] = True
    payload["detail"] = detail
    return payload


def _encoded_size(payload: dict[str, Any]) -> int:
    encoded = json.dumps(
        payload, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return len(encoded.encode("utf-8"))


def _trim_events(detail: dict[str, Any], limit: int) -> bool:
    events = detail.get("events")
    if not isinstance(events, list) or len(events) <= limit:
        return False
    detail["events"] = events[-limit:]
    return True


def _trim_runs(detail: dict[str, Any]) -> bool:
    tasks = detail.get("tasks")
    if not isinstance(tasks, dict):
        return False
    trimmed = False
    for task in tasks.values():
        if not isinstance(task, dict):
            continue
        runs = task.get("runs")
        if isinstance(runs, list) and len(runs) > _RUNS_PER_TASK_LIMIT:
            task["runs"] = runs[-_RUNS_PER_TASK_LIMIT:]
            trimmed = True
    return trimmed


def build_plan_detail_payload(
    detail: dict[str, Any], plan_name: str, project_root: Any = None
) -> dict[str, Any] | None:
    """Return the cloud envelope for *detail*, bounded to ``MAX_PAYLOAD_BYTES``.

    ``now`` is always removed. When the compact JSON encoding exceeds the cap,
    events shrink to the newest 500 then the newest 200, runs shrink to the
    last 3 per task, and the first fitting candidate is returned with
    ``truncated: true``. If even the fully trimmed payload is too large, this
    returns ``None``.
    """
    if not isinstance(detail, dict):
        return None
    source_intent_ref = detail.get("intent_ref")
    intent_ref = (
        source_intent_ref
        if isinstance(source_intent_ref, str) and source_intent_ref
        else None
    )
    root = str(project_root).rstrip("/") if project_root else None
    clean_detail = {
        key: _sanitize(value, root)
        for key, value in detail.items()
        if key != "now"
    }
    payload = _envelope(clean_detail, plan_name, intent_ref)
    if _encoded_size(payload) <= MAX_PAYLOAD_BYTES:
        return payload

    if _trim_events(clean_detail, _FIRST_EVENT_LIMIT):
        payload = _envelope(clean_detail, plan_name, intent_ref, truncated=True)
        if _encoded_size(payload) <= MAX_PAYLOAD_BYTES:
            return payload

    if _trim_events(clean_detail, _SECOND_EVENT_LIMIT):
        payload = _envelope(clean_detail, plan_name, intent_ref, truncated=True)
        if _encoded_size(payload) <= MAX_PAYLOAD_BYTES:
            return payload

    if _trim_runs(clean_detail):
        payload = _envelope(clean_detail, plan_name, intent_ref, truncated=True)
        if _encoded_size(payload) <= MAX_PAYLOAD_BYTES:
            return payload

    return None


def plan_detail_digest(payload: dict[str, Any]) -> str:
    """Return a stable SHA-256 hex digest of the canonical JSON envelope."""
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
