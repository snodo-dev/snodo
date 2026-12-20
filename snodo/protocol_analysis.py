"""Read-only validator, halt and first-pass measures per protocol cohort.

A cohort is the time-based period between saved protocol backups, not a
protocol version: the protocol's ``version`` field is structural and is not
bumped by edits, and a manual edit that leaves no backup starts no new period.
This module reads existing project records (the audit log, task state records
and protocol backup names) and returns plain data. It writes nothing and never
reads prompt or completion text.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from snodo.infrastructure.validator_outcomes import (
    SEVERITIES,
    aggregate_validator_outcomes,
)
from snodo.protocol_cohorts import build_protocol_cohorts
from snodo.protocol_store import list_protocol_backups
from snodo.run_statistics import summarize_task


# Raw halt types that describe an operational environment fault rather than a
# verdict about the work (ADR 015). The engine's canonical vocabulary folds
# these into ``environment_error``; older or hand-written records may carry the
# raw value directly, which is why classification reads ``raw_halt_type``
# before the canonical ``halt_type``.
_ENVIRONMENT_FAULT_RAW_TYPES = frozenset({
    "environment_error",
    "execution_error",
    "turn_budget_exhausted",
})

_NON_HALT_OUTCOMES = frozenset({
    "completed",
    "resolved",
    "passed",
    "pass",
    "none",
})

_ESCALATION_OUTCOMES = frozenset({"escalate", "escalated"})

_PHASE_ALIASES = {
    "pre_execute": "pre",
    "post_execute": "post",
}

_AUDIT_ARCHIVE_RE_TEMPLATE = r"{name}\.(\d{{4}})-w(\d{{2}})(?:\.(\d+))?$"


def _parse_time(value: Any) -> datetime | None:
    """Normalize a timestamp to UTC, returning ``None`` when invalid."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _audit_log_paths(log_path: Path) -> list[Path]:
    archives: list[tuple[tuple[int, int, int, str], Path]] = []
    pattern = re.compile(_AUDIT_ARCHIVE_RE_TEMPLATE.format(name=re.escape(log_path.name)))
    try:
        candidates = list(log_path.parent.glob(log_path.name + ".*-w*"))
    except OSError:
        candidates = []
    for path in candidates:
        match = pattern.fullmatch(path.name)
        if match is not None:
            key = (int(match[1]), int(match[2]), int(match[3] or 0), path.name)
            archives.append((key, path))
    return [path for _, path in sorted(archives)] + [log_path]


def _read_audit_events(log_path: Path) -> list[dict[str, Any]]:
    """Read audit event dictionaries without requiring a valid hash chain.

    The aggregator accepts decoded event dictionaries, so a malformed or
    minimal fixture record can still be reported as skipped instead of making
    the whole analysis unreadable. Non-JSON lines and non-mapping records are
    ignored here; the aggregator accounts for malformed validate payloads.
    """
    events: list[dict[str, Any]] = []
    for path in _audit_log_paths(log_path):
        try:
            stream = path.open(encoding="utf-8")
        except OSError:
            continue
        with stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    events.append(payload)
    return events


def _read_task_states(root: Path) -> dict[str, dict[str, Any]]:
    tasks_dir = root / ".snodo" / "tasks"
    try:
        directories = sorted(path for path in tasks_dir.iterdir() if path.is_dir())
    except OSError:
        return {}
    states: dict[str, dict[str, Any]] = {}
    for directory in directories:
        state_path = directory / "state.json"
        if not state_path.is_file():
            continue
        state = _read_json(state_path)
        recorded_id = state.get("task_id")
        task_id = recorded_id if isinstance(recorded_id, str) and recorded_id else directory.name
        states[task_id] = state
    return states


def _event_instant(event: Mapping[str, Any]) -> datetime | None:
    """Return an event's completion instant from its top-level or data fields."""
    for key in ("timestamp", "completed_at", "recorded_at"):
        instant = _parse_time(event.get(key))
        if instant is not None:
            return instant
    data = event.get("data")
    if isinstance(data, Mapping):
        for key in ("completed_at", "timestamp", "recorded_at"):
            instant = _parse_time(data.get(key))
            if instant is not None:
                return instant
    return None


def _event_in_window(event: Mapping[str, Any], start: datetime | None, end: datetime | None) -> bool:
    instant = _event_instant(event)
    if instant is None:
        return False
    if start is not None and instant < start:
        return False
    if end is not None and instant >= end:
        return False
    return True


def _normalized_event(event: dict[str, Any]) -> dict[str, Any]:
    data = event.get("data")
    if not isinstance(data, dict):
        return event
    phase = data.get("phase")
    normalized = _PHASE_ALIASES.get(phase) if isinstance(phase, str) else None
    if normalized is None:
        return event
    copied = dict(event)
    copied_data = dict(data)
    copied_data["phase"] = normalized
    copied["data"] = copied_data
    return copied


def _validator_payload(stats: Any) -> dict[str, Any]:
    severity_counts = dict(stats.severity_counts)
    reused_severity_counts = dict(stats.reused_severity_counts)
    fresh_total = stats.verdict_count
    reused_total = stats.reused_count
    total = fresh_total + reused_total
    counts = {severity: int(severity_counts.get(severity, 0)) for severity in SEVERITIES}
    rates = {
        severity: (counts[severity] / fresh_total if fresh_total else None)
        for severity in SEVERITIES
    }
    block_rate = stats.block_rate
    return {
        "severity_counts": severity_counts,
        "counts": counts,
        "fresh_counts": dict(counts),
        "pass": counts["pass"],
        "warn": counts["warn"],
        "blocker": counts["blocker"],
        "pass_count": counts["pass"],
        "warn_count": counts["warn"],
        "blocker_count": counts["blocker"],
        "verdict_count": fresh_total,
        "denominator": fresh_total,
        "denominators": {severity: fresh_total for severity in SEVERITIES},
        "rates": rates,
        "pass_rate": rates["pass"],
        "warn_rate": rates["warn"],
        "blocker_rate": rates["blocker"],
        "block_rate": block_rate,
        "reused_severity_counts": reused_severity_counts,
        "reused_counts": reused_severity_counts,
        "reused_count": reused_total,
        "reused_total": reused_total,
        "total_count": total,
        "reused_share": (reused_total / total) if total else None,
    }


def _validators_payload(validator_stats: Any) -> dict[str, dict[str, dict[str, Any]]]:
    return {
        validator_id: {
            phase: _validator_payload(phase_stats)
            for phase, phase_stats in sorted(phases.items())
        }
        for validator_id, phases in sorted(validator_stats.validators.items())
    }


def _attempt_recoveries(state: dict[str, Any]) -> int | None:
    halt = state.get("halt")
    if not isinstance(halt, dict):
        return None
    attempts = halt.get("attempts")
    if not isinstance(attempts, dict):
        return None
    total = attempts.get("total")
    if isinstance(total, (int, float)) and not isinstance(total, bool):
        return max(0, int(total) - 1)
    history = attempts.get("history")
    if isinstance(history, list):
        return max(0, len(history) - 1)
    return None


def _halt_details(state: dict[str, Any]) -> tuple[bool, str | None, str | None, bool, bool]:
    """Return (is_halt, raw_type, canonical_type, is_environment_fault, is_escalation)."""
    halt = state.get("halt")
    if not isinstance(halt, dict):
        return False, None, None, False, False
    raw_value = halt.get("raw_halt_type")
    canonical_value = halt.get("halt_type")
    if not isinstance(canonical_value, str) or not canonical_value:
        canonical_value = halt.get("final_decision")
    raw_type = raw_value if isinstance(raw_value, str) and raw_value else None
    canonical_type = (
        canonical_value if isinstance(canonical_value, str) and canonical_value else None
    )
    present = [value for value in (canonical_type, raw_type) if value is not None]
    if not present:
        return False, raw_type, canonical_type, False, False
    if all(str(value).lower() in _NON_HALT_OUTCOMES for value in present):
        return False, raw_type, canonical_type, False, False
    effective_raw = raw_type or canonical_type
    is_environment = bool(
        (raw_type in _ENVIRONMENT_FAULT_RAW_TYPES)
        or (canonical_type in _ENVIRONMENT_FAULT_RAW_TYPES)
        or canonical_type == "environment_error"
    )
    is_escalation = any(
        str(value).lower() in _ESCALATION_OUTCOMES for value in present
    )
    return True, effective_raw, canonical_type or raw_type, is_environment, is_escalation


def _cohort_measures(
    item_ids: list[str],
    task_states: Mapping[str, dict[str, Any]],
    events: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    outcomes = []
    for task_id in item_ids:
        state = task_states.get(task_id)
        if state is not None:
            outcomes.append(summarize_task(task_id, state))

    first_pass_count = sum(outcome.first_pass is True for outcome in outcomes)
    not_first_pass_count = sum(outcome.first_pass is False for outcome in outcomes)
    first_pass_unknown = sum(outcome.first_pass is None for outcome in outcomes)
    first_pass_known = first_pass_count + not_first_pass_count
    first_pass_rate = (
        first_pass_count / first_pass_known if first_pass_known else None
    )

    recoveries = 0
    tasks_with_recoveries = 0
    recovery_unknown = 0
    escalations = 0
    halt_count = 0
    environment_fault_count = 0
    raw_halt_types: Counter[str] = Counter()
    halt_types: Counter[str] = Counter()
    for task_id in item_ids:
        state = task_states.get(task_id)
        if state is None:
            continue
        count = _attempt_recoveries(state)
        if count is None:
            recovery_unknown += 1
        else:
            recoveries += count
            if count > 0:
                tasks_with_recoveries += 1

        is_halt, raw_type, canonical_type, is_environment, is_escalation = _halt_details(state)
        if is_escalation:
            escalations += 1
        if not is_halt:
            continue
        halt_count += 1
        if is_environment:
            environment_fault_count += 1
        if raw_type:
            raw_halt_types[raw_type] += 1
        if canonical_type:
            halt_types[canonical_type] += 1

    validator_stats = aggregate_validator_outcomes(
        _normalized_event(event) for event in events
    )
    task_count = len(item_ids)
    environment_fault_share = (
        environment_fault_count / halt_count if halt_count else None
    )
    return {
        "task_count": task_count,
        "validators": _validators_payload(validator_stats),
        "skipped_events": validator_stats.skipped_events,
        "first_pass": {
            "rate": first_pass_rate,
            "first_pass_rate": first_pass_rate,
            "count": first_pass_count,
            "first_pass_count": first_pass_count,
            "not_first_pass_count": not_first_pass_count,
            "known_count": first_pass_known,
            "denominator": first_pass_known,
            "unknown_count": first_pass_unknown,
            "unknown": first_pass_unknown,
            "total": task_count,
        },
        "first_pass_rate": first_pass_rate,
        "first_pass_count": first_pass_count,
        "first_pass_unknown_count": first_pass_unknown,
        "recoveries": recoveries,
        "recovery_count": recoveries,
        "tasks_with_recoveries": tasks_with_recoveries,
        "recovery_unknown_count": recovery_unknown,
        "recoveries_per_task": (recoveries / task_count) if task_count else None,
        "escalations": escalations,
        "escalation_count": escalations,
        "escalations_per_task": (escalations / task_count) if task_count else None,
        "halts": {
            "count": halt_count,
            "denominator": halt_count,
            "environment_faults": environment_fault_count,
            "environment_fault_count": environment_fault_count,
            "environment_fault_share": environment_fault_share,
            "raw_halt_types": dict(raw_halt_types),
            "halt_types": dict(halt_types),
        },
        "halt_count": halt_count,
        "halt_types": dict(halt_types),
        "raw_halt_types": dict(raw_halt_types),
        "environment_fault_count": environment_fault_count,
        "environment_fault_share": environment_fault_share,
        "environment_fault_rate": environment_fault_share,
        "environment_faults": {
            "numerator": environment_fault_count,
            "denominator": halt_count,
            "share": environment_fault_share,
            "rate": environment_fault_share,
        },
    }


def analyze_protocol_cohorts(project_root: str | Path) -> dict[str, Any]:
    """Measure validators, halts and first-pass outcomes in each cohort.

    ``project_root`` is read for ``.snodo/protocol.yml.bak-*`` names, audit
    events in ``.snodo/audit.log`` (and its weekly archives), and task state
    records in ``.snodo/tasks/*/state.json``. Tasks are assigned to a cohort by
    completion time through :func:`build_protocol_cohorts`; validate events are
    filtered to each window by their event timestamp before being passed to
    :func:`aggregate_validator_outcomes`. Tasks without a valid completion time
    are reported as unassigned and tasks spanning a boundary are reported as
    spanning, never silently dropped or counted in a cohort.
    """
    root = Path(project_root)
    backups = list_protocol_backups(root)
    task_states = _read_task_states(root)
    items = [
        {
            "id": task_id,
            "started_at": state.get("started_at"),
            "completed_at": state.get("completed_at"),
        }
        for task_id, state in task_states.items()
    ]
    grouping = build_protocol_cohorts(backups, items)
    events = _read_audit_events(root / ".snodo" / "audit.log")
    events_without_timestamp = sum(
        _event_instant(event) is None for event in events
    )

    cohorts: list[dict[str, Any]] = []
    for window in grouping["windows"]:
        start = _parse_time(window["start"])
        end = _parse_time(window["end"])
        item_ids = list(window["item_ids"])
        window_events = [
            event for event in events if _event_in_window(event, start, end)
        ]
        cohort = {
            "start": window["start"],
            "end": window["end"],
            "item_ids": item_ids,
            "task_ids": item_ids,
        }
        cohort.update(_cohort_measures(item_ids, task_states, window_events))
        cohorts.append(cohort)

    return {
        "note": (
            "Cohorts are time-based periods between saved protocol backups, "
            "not protocol versions."
        ),
        "basis": "time-based periods, not protocol versions",
        "cohorts_are_time_based": True,
        "cohorts": cohorts,
        "windows": cohorts,
        "unassigned_ids": list(grouping["unassigned_ids"]),
        "unassigned_count": grouping["unassigned_count"],
        "unassigned": {
            "task_ids": list(grouping["unassigned_ids"]),
            "count": grouping["unassigned_count"],
        },
        "spanning_ids": list(grouping["spanning_ids"]),
        "spanning_count": grouping["spanning_count"],
        "spanning": {
            "task_ids": list(grouping["spanning_ids"]),
            "count": grouping["spanning_count"],
        },
        "ignored_backup_count": grouping["ignored_backup_count"],
        "events_without_timestamp": events_without_timestamp,
    }


# Convenience aliases for callers that name the analysis rather than the windows.
build_protocol_analysis = analyze_protocol_cohorts
protocol_analysis = analyze_protocol_cohorts
analyze_cohorts = analyze_protocol_cohorts
