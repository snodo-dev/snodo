"""Compact audited summaries for session decision updates.

FILE: snodo/infrastructure/decision_audit.py

The session checkpoint keeps full decision records. The hash-chained audit log
keeps only what identifies a changed entry, plus a digest of the full record so
it can be checked against the checkpoint. No task spec or validator
justification text goes into audited halt or task_failure entries.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from snodo.infrastructure.state import _json_default

_REASON_LIMIT = 200


def canonical_digest(entry: Any) -> str:
    """SHA-256 of *entry* as canonical JSON (sorted keys, compact, UTF-8).

    The entry is first round-tripped through the same JSON default used by the
    session store, so the digest matches the value read back from the
    checkpoint. Any unserialisable or unusual entry still yields a digest.
    """
    try:
        normalized = json.loads(json.dumps(entry, default=_json_default))
        canonical = json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    except Exception:
        canonical = repr(entry)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _safe_value(value: Any) -> Any:
    """Return a JSON-safe scalar for an audited summary field."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        return str(value)
    except Exception:
        return ""


def _one_line(value: Any) -> str:
    """Collapse *value* to one line of at most 200 characters."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = str(value)
        except Exception:
            text = ""
    return " ".join(text.split())[:_REASON_LIMIT]


def _task_ref(entry: dict, fallback: Any) -> Any:
    """Resolve the task reference from the entry, then the map key."""
    for name in ("task_ref", "task_id"):
        if name in entry and entry[name] is not None:
            return _safe_value(entry[name])
    return _safe_value(fallback)


def _validator_records(items: Any) -> tuple[list[dict], list[str], list[str]]:
    """Split validator result records into validators, blockers, abstainers.

    Abstention is recognised the repository's existing way: severity is None
    and the result is not an error.
    """
    validators: list[dict] = []
    blockers: list[str] = []
    abstained: list[str] = []
    if not isinstance(items, list):
        return validators, blockers, abstained
    for item in items:
        if not isinstance(item, dict):
            continue
        validator_id = item.get("validator_id")
        severity = item.get("severity")
        validators.append({
            "validator_id": _safe_value(validator_id),
            "severity": _safe_value(severity),
        })
        if isinstance(validator_id, str):
            if severity == "blocker":
                blockers.append(validator_id)
            elif severity is None and not item.get("error", False):
                abstained.append(validator_id)
    return validators, blockers, abstained


def _minimal_summary(task_ref: Any, entry: Any) -> dict:
    summary: dict = {}
    if task_ref is not None:
        summary["task_ref"] = _safe_value(task_ref)
    try:
        summary["sha256"] = canonical_digest(entry)
    except Exception:
        summary["sha256"] = hashlib.sha256(b"").hexdigest()
    return summary


def summarize_halt_entry(task_ref: Any, entry: Any) -> dict:
    """Build the audited summary of one halt decision entry."""
    try:
        if not isinstance(entry, dict):
            return _minimal_summary(task_ref, entry)
        summary: dict = {"task_ref": _task_ref(entry, task_ref)}
        for name in ("status", "halt_type", "raw_halt_type", "phase"):
            if name in entry:
                summary[name] = _safe_value(entry[name])
        if entry.get("reason") is not None:
            summary["reason"] = _one_line(entry["reason"])
        results = entry.get("validator_results")
        if isinstance(results, list):
            validators, blockers, abstained = _validator_records(results)
            summary["blocker_validators"] = blockers
            summary["abstained_validators"] = abstained
            summary["validators"] = validators
        summary["sha256"] = canonical_digest(entry)
        return summary
    except Exception:
        return _minimal_summary(task_ref, entry)


def summarize_task_failure_entry(task_ref: Any, entry: Any) -> dict:
    """Build the audited summary of one task_failure decision entry."""
    try:
        if not isinstance(entry, dict):
            return _minimal_summary(task_ref, entry)
        summary: dict = {"task_ref": _task_ref(entry, task_ref)}
        for name in ("attempt", "branch", "phase", "timestamp"):
            if name in entry:
                summary[name] = _safe_value(entry[name])
        failed = entry.get("failed_validators")
        if isinstance(failed, list):
            validators, _, _ = _validator_records(failed)
            summary["validators"] = validators
        summary["sha256"] = canonical_digest(entry)
        return summary
    except Exception:
        return _minimal_summary(task_ref, entry)


_SUMMARIZERS = {
    "halt": summarize_halt_entry,
    "task_failure": summarize_task_failure_entry,
}


def _values_equal(first: Any, second: Any) -> bool:
    try:
        return first == second
    except Exception:
        return False


def changed_entries(value: dict, previous: Any) -> dict:
    """Return the entries of *value* added to or changed from *previous*."""
    previous_map = previous if isinstance(previous, dict) else {}
    return {
        task_ref: entry
        for task_ref, entry in value.items()
        if task_ref not in previous_map
        or not _values_equal(previous_map[task_ref], entry)
    }


def removed_entries(value: dict, previous: Any) -> list:
    """Return sorted names of map entries present in *previous* but absent from *value*."""
    if not isinstance(previous, dict):
        return []
    return sorted(
        (_safe_value(task_ref) for task_ref in previous if task_ref not in value),
        key=str,
    )


def audited_decision_update(
    key: str,
    value: Any,
    previous: Any,
    previous_present: bool = True,
) -> tuple[bool, Any]:
    """Return ``(should_audit, audited_value)`` for a decision update.

    Classification updates change the checkpoint but emit no event; an
    unchanged value emits no event for any key. Map decisions audit only added
    or changed entries, and halt/task_failure entries are summarised.
    """
    if key == "classification":
        return False, None
    if previous_present and _values_equal(value, previous):
        return False, None
    if isinstance(value, dict):
        changed: Any = changed_entries(value, previous)
    else:
        changed = value
    if key in _SUMMARIZERS and isinstance(changed, dict):
        return True, {
            task_ref: _SUMMARIZERS[key](task_ref, entry)
            for task_ref, entry in changed.items()
        }
    return True, changed
