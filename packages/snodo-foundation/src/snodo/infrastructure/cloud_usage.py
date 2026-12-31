"""Cloud-bound projection of persisted provider usage records."""

import json
import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

_logger = logging.getLogger(__name__)


class UsageRecord(BaseModel):
    """Pinned provider-usage projection for cloud interface v7."""

    model_config = ConfigDict(extra="allow")
    role: Literal["coder", "validator", "recon"]
    task_ref: str | None = None
    attempt: int | None = None
    validator_id: str | None = None
    phase: Literal["pre", "post"] | None = None
    agent: str | None = None
    coder: str | None = None
    model: str
    served_model: str | None = None
    provider: str | None = None
    calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cost_usd: float | None = None
    duration_ms: float | None = None
    outcome: Literal["succeeded", "failed", "timed_out"]
    error_class: str | None = None


def _aggregate_usage(records: list[dict], role: str, **identity: Any) -> dict | None:
    """Project per-call records while preserving unknowns and provider costs."""
    if not records:
        return None
    out: dict[str, Any] = {"role": role, **identity}
    for key in ("model", "served_model", "provider"):
        out[key] = next((r.get(key) for r in records if r.get(key)), "" if key == "model" else None)
    out["calls"] = len(records)
    for target, aliases in {
        "input_tokens": ("input_tokens", "prompt_tokens"),
        "output_tokens": ("output_tokens", "completion_tokens"),
        "cache_read_tokens": ("cache_read_tokens",),
        "cache_write_tokens": ("cache_write_tokens",),
    }.items():
        values = [next((r.get(key) for key in aliases if key in r), None) for r in records]
        out[target] = sum(values) if all(isinstance(v, (int, float)) for v in values) else None
    costs = [r.get("cost") if r.get("cost_source") == "provider" else None for r in records]
    out["cost_usd"] = sum(costs) if all(isinstance(v, (int, float)) for v in costs) else None
    durations = [r.get("duration_ms") for r in records]
    out["duration_ms"] = sum(durations) if all(isinstance(v, (int, float)) for v in durations) else None
    outcomes = {r.get("outcome") for r in records}
    out["outcome"] = "timed_out" if "timed_out" in outcomes else "succeeded" if outcomes <= {"success", "succeeded"} else "failed"
    out["error_class"] = next((r.get("error_class") for r in records if r.get("error_class")), None)
    return out


_RECOVERY_SUFFIX = re.compile(r"_fix_[1-9][0-9]*$")


def _safe_task_ref(task_ref: Any) -> bool:
    """Whether *task_ref* is a single safe directory name."""
    return (
        isinstance(task_ref, str)
        and bool(task_ref)
        and task_ref not in (".", "..")
        and "/" not in task_ref
        and "\\" not in task_ref
        and Path(task_ref).name == task_ref
    )


def _existing_task_state_ref(project_root: str, task_ref: str) -> str | None:
    """Resolve a task id to the existing task state that owns its usage.

    A task's own state directory is preferred. A recovery round's id
    (``<ticket>_fix_N``) belongs to the ticket it was spawned from, whose
    state already exists; resolving it there keeps the round's records with
    its ticket. No directory is created here.
    """
    try:
        if not isinstance(project_root, str) or not project_root:
            return None
        if not _safe_task_ref(task_ref):
            return None
        tasks_dir = Path(project_root) / ".snodo" / "tasks"
        try:
            tasks_resolved = tasks_dir.resolve()
        except (OSError, ValueError):
            return None
        candidate = task_ref
        seen: set[str] = set()
        while candidate and candidate not in seen:
            seen.add(candidate)
            task_dir = tasks_dir / candidate
            try:
                state_dir = task_dir.resolve()
                if (
                    state_dir.parent == tasks_resolved
                    and (state_dir / "state.json").is_file()
                ):
                    return candidate
            except (OSError, ValueError):
                pass
            match = _RECOVERY_SUFFIX.search(candidate)
            if match is None:
                break
            candidate = candidate[: match.start()]
        return None
    except Exception as exc:
        _logger.debug("Could not resolve task usage state: %s", type(exc).__name__)
        return None


def resolve_task_state_ref(
    project_root: str,
    task_ref: str,
    *,
    allow_create: bool = False,
) -> str | None:
    """Return the task directory name that should hold *task_ref*'s records.

    Existing task state (including the owning ticket of a recovery round) is
    used first. Ad-hoc ``task_...`` ids may create their task state as before;
    any other id with no existing state returns None so no stray folder is
    left behind.
    """
    existing = _existing_task_state_ref(project_root, task_ref)
    if existing:
        return existing
    if allow_create and _safe_task_ref(task_ref) and task_ref.startswith("task_"):
        return task_ref
    return None


def _task_id_matches(record: dict, task_ref: str) -> bool:
    """Whether a persisted row belongs to *task_ref* (or predates task ids)."""
    record_task = record.get("task_id")
    if not isinstance(record_task, str) or not record_task or record_task == "unknown":
        return True
    return record_task == task_ref


def task_usage_records(project_root: str, task_ref: str) -> list[dict]:
    """Build coder usage records from the task's persisted usage list."""
    try:
        state_ref = _existing_task_state_ref(project_root, task_ref)
        if state_ref is None:
            return []
        state = json.loads(
            (Path(project_root) / ".snodo" / "tasks" / state_ref / "state.json").read_text()
        )
    except (OSError, ValueError) as exc:
        _logger.debug("Could not read task usage: %s", type(exc).__name__)
        return []
    if not isinstance(state, dict):
        return []
    usage = state.get("usage", [])
    if not isinstance(usage, list):
        return []
    calls = [
        r for r in usage
        if isinstance(r, dict)
        and r.get("role") == "coder"
        and _task_id_matches(r, task_ref)
    ]
    if not calls:
        return []
    match = re.search(r"_fix_(\d+)$", task_ref)
    row = _aggregate_usage(
        calls, "coder", task_ref=task_ref,
        attempt=int(match.group(1)) if match else 0,
        coder=str(calls[0].get("coder") or "litellm"),
    )
    return [row] if row else []


_JOB_ID = re.compile(r"[A-Za-z0-9_.-]+\Z")
_VALIDATOR_ROLE_PREFIX = "validator:"


def _call_timestamp(value: Any) -> float | None:
    """Return a JSON usage timestamp as seconds, or None when malformed."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        try:
            return parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _project_validator_usage(
    usage: list,
    task_ref: str,
    phase: Literal["pre", "post"],
    since_value: float,
) -> list[dict]:
    """Project validator rows for one task, phase and time window."""
    groups: dict[tuple[str, str], list[dict]] = {}
    first_call: dict[tuple[str, str], tuple[float, int]] = {}
    for index, record in enumerate(usage):
        if not isinstance(record, dict):
            continue
        role = record.get("role")
        if not isinstance(role, str) or not role.startswith(_VALIDATOR_ROLE_PREFIX):
            continue
        validator_id = role[len(_VALIDATOR_ROLE_PREFIX):]
        if not validator_id:
            continue
        if record.get("task_id") != task_ref:
            continue
        timestamp = _call_timestamp(record.get("timestamp"))
        if timestamp is None or timestamp < since_value:
            continue
        model = record.get("model")
        if not isinstance(model, str) or not model:
            continue
        outcome = record.get("outcome")
        if outcome is not None and not isinstance(outcome, str):
            continue
        key = (validator_id, model)
        if key not in groups:
            groups[key] = []
            first_call[key] = (timestamp, index)
        elif timestamp < first_call[key][0]:
            first_call[key] = (timestamp, first_call[key][1])
        groups[key].append(record)
    rows: list[dict] = []
    for validator_id, model in sorted(groups, key=lambda key: first_call[key]):
        try:
            row = _aggregate_usage(
                groups[(validator_id, model)],
                "validator",
                task_ref=task_ref,
                attempt=None,
                validator_id=validator_id,
                phase=phase,
            )
            if row is None:
                continue
            UsageRecord.model_validate(row)
        except Exception as exc:
            _logger.debug("Could not project validator usage row: %s", type(exc).__name__)
            continue
        rows.append(row)
    return rows


def validator_usage_records(
    project_root: str,
    job_id: str,
    task_ref: str,
    phase: Literal["pre", "post"],
    since: float,
) -> list[dict]:
    """Build validator usage rows from one job's persisted usage list."""
    try:
        if (
            not isinstance(job_id, str)
            or not _JOB_ID.fullmatch(job_id)
            or job_id in (".", "..")
        ):
            return []
        if phase not in ("pre", "post"):
            return []
        if (
            isinstance(since, bool)
            or not isinstance(since, (int, float))
            or not math.isfinite(float(since))
        ):
            return []
        since_value = float(since)
        jobs_dir = Path(project_root) / ".snodo" / "jobs"
        job_dir = jobs_dir / job_id
        if not job_dir.is_dir() or job_dir.resolve().parent != jobs_dir.resolve():
            return []
        state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            return []
        usage = state.get("usage", [])
        if not isinstance(usage, list):
            return []
        return _project_validator_usage(usage, task_ref, phase, since_value)
    except Exception as exc:
        _logger.debug("Could not read validator usage: %s", type(exc).__name__)
        return []


def validator_task_usage_records(
    project_root: str,
    task_ref: str,
    phase: Literal["pre", "post"],
    since: float,
) -> list[dict]:
    """Build validator usage rows from a task's persisted usage list.

    Used when no job owns the run (a plan run in the foreground). A recovery
    round reads its ticket's state, while the rows still belong to the round.
    """
    try:
        if phase not in ("pre", "post"):
            return []
        if (
            isinstance(since, bool)
            or not isinstance(since, (int, float))
            or not math.isfinite(float(since))
        ):
            return []
        since_value = float(since)
        state_ref = _existing_task_state_ref(project_root, task_ref)
        if state_ref is None:
            return []
        state = json.loads(
            (Path(project_root) / ".snodo" / "tasks" / state_ref / "state.json").read_text(
                encoding="utf-8"
            )
        )
        if not isinstance(state, dict):
            return []
        usage = state.get("usage", [])
        if not isinstance(usage, list):
            return []
        return _project_validator_usage(usage, task_ref, phase, since_value)
    except Exception as exc:
        _logger.debug("Could not read task validator usage: %s", type(exc).__name__)
        return []


# How long a validation phase waits for its own in-flight validator calls to
# save their usage rows, and how often it checks. Module constants so tests
# can shorten the wait without changing the production bound.
VALIDATOR_USAGE_WAIT_SECONDS = 2.0
VALIDATOR_USAGE_POLL_SECONDS = 0.05


def validator_phase_usage(
    project_root: str,
    engine_job_id: Any,
    task_ref: str,
    phase: Literal["pre", "post"],
    since: float,
    *,
    wait_seconds: float | None = None,
    poll_seconds: float | None = None,
) -> list[dict]:
    """Return one phase's validator usage rows, waiting briefly for inflight calls.

    The job id is resolved the same way the usage tracker files calls: the
    ``SNODO_JOB_ID`` environment variable first, then the id given to the
    engine. Calls still in flight for this task and job are given up to the
    wait limit to save their rows before the job records are read. With no
    job (a plan run in the foreground), the task's own persisted usage is
    read instead. Any failure returns an empty list so usage never affects a
    validation result.
    """
    try:
        root = os.environ.get("SNODO_PROJECT_ROOT") or project_root or ""
        if not isinstance(root, str) or not root:
            return []
        raw_job_id = os.environ.get("SNODO_JOB_ID") or engine_job_id or ""
        if not isinstance(raw_job_id, str):
            raw_job_id = ""
        if raw_job_id in ("", "unknown"):
            job_id = ""
        elif raw_job_id in (".", "..") or not _JOB_ID.fullmatch(raw_job_id):
            return []
        else:
            job_id = raw_job_id
        if phase not in ("pre", "post"):
            return []
        if (
            isinstance(since, bool)
            or not isinstance(since, (int, float))
            or not math.isfinite(float(since))
        ):
            return []
        since_value = float(since)
        if not job_id:
            return validator_task_usage_records(root, task_ref, phase, since_value)

        from snodo.infrastructure.inflight_calls import job_dir_for, read_calls

        job_dir = job_dir_for(job_id)
        if job_dir is None:
            jobs_dir = Path(root) / ".snodo" / "jobs"
            candidate = jobs_dir / job_id
            try:
                if candidate.is_dir() and candidate.resolve().parent == jobs_dir.resolve():
                    job_dir = candidate
            except (OSError, ValueError) as exc:
                _logger.debug("Could not resolve validator job dir: %s", type(exc).__name__)
                job_dir = None

        if job_dir is not None:
            limit = VALIDATOR_USAGE_WAIT_SECONDS if wait_seconds is None else wait_seconds
            poll = VALIDATOR_USAGE_POLL_SECONDS if poll_seconds is None else poll_seconds
            deadline = time.monotonic() + max(0.0, float(limit))
            while True:
                waiting = False
                calls = read_calls(job_dir)
                if isinstance(calls, list):
                    for call in calls:
                        if not isinstance(call, dict):
                            continue
                        role = call.get("role")
                        if not isinstance(role, str) or not role.startswith(_VALIDATOR_ROLE_PREFIX):
                            continue
                        if call.get("task_ref") != task_ref:
                            continue
                        started = _call_timestamp(call.get("started_at"))
                        if started is not None and started < since_value:
                            continue
                        waiting = True
                        break
                if not waiting:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(max(0.001, float(poll)), remaining))

        rows = validator_usage_records(root, job_id, task_ref, phase, since_value)
        return rows if isinstance(rows, list) else []
    except Exception as exc:
        _logger.debug("Could not collect validator usage for %s: %s", phase, type(exc).__name__)
        return []
