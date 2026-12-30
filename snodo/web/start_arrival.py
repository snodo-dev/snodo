"""Read the newest task job's arrival and stages for the getting-started page.

``read_arrival(project)`` returns ``None`` while the project has no job with a
task.  Otherwise it returns a plain dictionary::

    {
      "text": str,  # the task's words, at most 400 characters
      "stages": [
        {"name": str, "state": "done" | "now" | "later" | "failed", "note": str},
        ...  # four, in order
      ],
    }

The reader only reads files under the project's ``.snodo`` folder and never
writes.  Missing, broken or half-written files become empty records.  The stage
states are words for this page only; no recorded value is added or changed.
Keys in the words and notes are hidden with the project's redaction.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from snodo.infrastructure.plan_files import _inside, _jobs, _metadata, _redact

__all__ = ["read_arrival"]

STAGE_NAMES = (
    "Checks before coding",
    "Writing the code",
    "Tests and acceptance",
    "Merging into main",
)

_TEXT_LIMIT = 400
_NOTE_LIMIT = 200
_STATE_BYTES = 1024 * 1024
_INFLIGHT_BYTES = 256 * 1024
_LOG_BYTES = 64 * 1024

_TERMINAL_STATUSES = {
    "completed", "failed", "cancelled", "unmerged", "blocked", "errored",
    "error", "killed", "stopped",
}
_FAILURE_STATUSES = {
    "failed", "cancelled", "unmerged", "blocked", "errored", "error",
    "killed", "stopped",
}
_PASS_OUTCOMES = {"passed", "pass", "ok", "success", "succeeded", "proceed", "proceed_with_log"}
_FAIL_OUTCOMES = {
    "blocked", "block", "escalated", "escalate", "recovery", "failed", "fail",
    "error", "rejected", "denied", "not_passed", "invalid", "stopped",
}
_BLOCKED_DECISIONS = {
    "blocker", "blocked", "escalate", "escalated", "validator_error",
    "internal_error", "environment_error", "constraint", "wf3",
    "max_iterations", "turn_budget_exhausted", "recovery_exhausted",
    "recovery_stalled", "head_not_moved", "no_file_operations", "failed",
    "fail", "error", "cancelled", "stopped", "unmerged", "block",
}
_COMPLETED_DECISIONS = {"completed", "complete", "success", "succeeded", "passed", "ok"}


def _json_value(job: Path, root: Path, name: str, limit: int) -> Any:
    path = _inside(job / name, root)
    if path is None or not path.is_file():
        return None
    try:
        if path.stat().st_size > limit:
            return None
        with path.open("rb") as stream:
            raw = stream.read(limit)
        return json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RuntimeError):
        return None


def _json_object(job: Path, root: Path, name: str, limit: int) -> dict[str, Any]:
    value = _json_value(job, root, name, limit)
    return value if isinstance(value, dict) else {}


def _clean(value: Any, limit: int = _NOTE_LIMIT) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(_redact(value).split()).strip()
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _task_words(meta: dict[str, Any]) -> str | None:
    for key in ("description", "spec", "task", "prompt", "text"):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            words = _redact(value).strip()
            return words[:_TEXT_LIMIT]
    return None


def _string(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _inflight(job: Path, root: Path) -> tuple[bool, list[str]]:
    value = _json_value(job, root, "inflight.json", _INFLIGHT_BYTES)
    if isinstance(value, dict) and isinstance(value.get("calls"), list):
        records = value["calls"]
    elif isinstance(value, dict):
        records = list(value.values())
    elif isinstance(value, list):
        records = value
    else:
        records = []

    calls: list[tuple[float, str]] = []
    for record in records:
        if isinstance(record, dict):
            role = record.get("role")
            started = record.get("started_at")
        elif isinstance(record, str):
            role = record
            started = None
        else:
            continue
        if not isinstance(role, str) or not role.strip():
            continue
        stamp = float(started) if isinstance(started, (int, float)) and not isinstance(started, bool) else 0.0
        calls.append((stamp, role.strip()))
    calls.sort(key=lambda item: item[0], reverse=True)

    coder = False
    validators: list[str] = []
    for _, role in calls:
        lowered = role.lower()
        if lowered == "coder" or lowered.startswith("coder:"):
            coder = True
        elif lowered.startswith("validator:"):
            name = role.split(":", 1)[1].strip()
            if name and name not in validators:
                validators.append(name)
        elif lowered == "validator":
            if "" not in validators:
                validators.append("")
    return coder, validators


def _phase(data: Any) -> dict[str, Any] | None:
    if isinstance(data, dict):
        return data
    return None


def _results(phase: dict[str, Any] | None) -> list[Any]:
    if not isinstance(phase, dict):
        return []
    for key in ("validator_results", "results"):
        value = phase.get(key)
        if isinstance(value, list):
            return value
    return []


def _result_failing(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    passed = result.get("passed")
    if isinstance(passed, bool):
        return not passed
    if result.get("error") is True:
        return True
    severity = result.get("severity")
    if isinstance(severity, str):
        lowered = severity.strip().lower()
        if lowered in ("", "pass", "passed", "ok", "skipped", "skip", "none"):
            return False
        return True
    error = result.get("error")
    return bool(error) if error not in (None, False) else False


def _phase_outcome(phase: dict[str, Any] | None) -> str:
    if not isinstance(phase, dict):
        return ""
    outcome = phase.get("outcome")
    if isinstance(outcome, str) and outcome.strip():
        return outcome.strip().lower()
    passed = phase.get("passed")
    if isinstance(passed, bool):
        return "passed" if passed else "blocked"
    policy = phase.get("policy_decision")
    if isinstance(policy, dict):
        action = _string(policy.get("action") or policy.get("decision"))
        if action in _PASS_OUTCOMES:
            return "passed"
        if action in _BLOCKED_DECISIONS or action in _FAIL_OUTCOMES:
            return "blocked"
    results = _results(phase)
    if results:
        return "passed" if not any(_result_failing(r) for r in results) else "blocked"
    return ""


def _phase_passed(phase: dict[str, Any] | None) -> bool:
    if not isinstance(phase, dict):
        return False
    outcome = _phase_outcome(phase)
    if outcome in _PASS_OUTCOMES:
        return True
    if outcome:
        return False
    results = _results(phase)
    return bool(results) and not any(_result_failing(r) for r in results)


def _phase_failed(phase: dict[str, Any] | None) -> bool:
    if not isinstance(phase, dict):
        return False
    outcome = _phase_outcome(phase)
    if outcome in _PASS_OUTCOMES:
        return False
    if outcome == "skipped":
        return False
    if outcome in _FAIL_OUTCOMES:
        return True
    return any(_result_failing(r) for r in _results(phase))


def _phase_reason(phase: dict[str, Any] | None) -> str:
    if not isinstance(phase, dict):
        return ""
    for key in ("reason", "message", "error"):
        value = phase.get(key)
        if isinstance(value, str) and value.strip():
            return value
    results = _results(phase)
    ordered = [r for r in results if _result_failing(r)] + [r for r in results if not _result_failing(r)]
    for result in ordered:
        if not isinstance(result, dict):
            continue
        for key in ("justification", "message", "reason", "error"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value
        name = _first_text(result.get("validator_id"), result.get("name"))
        if name:
            return f"{name} did not pass"
    policy = phase.get("policy_decision")
    if isinstance(policy, dict):
        for key in ("justification", "reason", "message"):
            value = policy.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _has_coder_record(state: dict[str, Any]) -> bool:
    telemetry = state.get("tool_telemetry")
    if isinstance(telemetry, list):
        for row in telemetry:
            if not isinstance(row, dict):
                continue
            role = row.get("role")
            if isinstance(role, str) and role.strip():
                lowered = role.strip().lower()
                if lowered == "coder" or lowered.startswith("coder:"):
                    return True
            elif row.get("tool") or row.get("target_path"):
                return True
    usage = state.get("usage")
    if isinstance(usage, list):
        for row in usage:
            if not isinstance(row, dict):
                continue
            role = _string(row.get("role"))
            if role == "coder" or role.startswith("coder:"):
                return True
            if not role and (row.get("source") == "inplace_coder" or row.get("coder")):
                return True
    for key in ("attempt_written_files", "files_changed", "artifacts", "coder_report"):
        value = state.get(key)
        if isinstance(value, list) and value:
            return True
        if isinstance(value, dict) and value:
            return True
    return False


def _coder_dispatches(halt: dict[str, Any]) -> int:
    attempts = halt.get("attempts")
    if isinstance(attempts, dict):
        value = attempts.get("coder_dispatches")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return 0


def _stdout_text(job: Path, root: Path) -> str:
    path = _inside(job / "stdout.log", root)
    if path is None or not path.is_file():
        return ""
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - _LOG_BYTES))
            return stream.read(_LOG_BYTES).decode("utf-8", errors="replace").lower()
    except OSError:
        return ""


def _editing_file(state: dict[str, Any]) -> str:
    telemetry = state.get("tool_telemetry")
    if not isinstance(telemetry, list):
        return ""
    for row in reversed(telemetry):
        if not isinstance(row, dict):
            continue
        role = _string(row.get("role"))
        if role and role != "coder" and not role.startswith("coder:"):
            continue
        target = _first_text(row.get("target_path"), row.get("path"), row.get("file"))
        if target:
            name = target.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            cleaned = _clean(name, 80)
            if cleaned:
                return cleaned
    return ""


def _changed_note(state: dict[str, Any], halt: dict[str, Any]) -> str:
    names: list[str] = []

    def add(values: Any) -> None:
        if not isinstance(values, list):
            return
        for item in values:
            if isinstance(item, str) and item.strip():
                cleaned = _clean(item, 80)
                if cleaned and cleaned not in names:
                    names.append(cleaned)

    cost = state.get("cost")
    if isinstance(cost, dict):
        change = cost.get("change_size")
        if isinstance(change, dict):
            add(change.get("paths"))
    add(state.get("files_changed"))
    add(halt.get("artifacts"))
    add(halt.get("files_changed"))
    if names:
        shown = ", ".join(names[:3])
        extra = len(names) - 3
        return _clean(f"changed {shown}" + (f" and {extra} more" if extra > 0 else ""), _NOTE_LIMIT)
    return "the code is written"


def _merged_note(state: dict[str, Any], halt: dict[str, Any]) -> str:
    for container in (halt, state):
        for key in ("merged_into", "target_branch", "base_branch", "branch"):
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                cleaned = _clean(value, 80)
                if cleaned:
                    return f"merged into {cleaned}"
    return "merged into main"


def _stop_reason(
    stage_index: int,
    halt: dict[str, Any],
    state: dict[str, Any],
    pre: dict[str, Any] | None,
    post: dict[str, Any] | None,
) -> str:
    candidates: list[Any] = []
    for key in ("reason", "blocker_reason", "message", "detail", "error"):
        value = halt.get(key)
        if isinstance(value, str) and value.strip():
            candidates.append(value)
    phase = pre if stage_index == 0 else post if stage_index == 2 else None
    phase_reason = _phase_reason(phase)
    if phase_reason:
        candidates.append(phase_reason)
    for key in ("reason", "blocker_reason", "error", "message", "detail"):
        value = state.get(key)
        if isinstance(value, str) and value.strip():
            candidates.append(value)
    overall = halt.get("validator_results")
    if isinstance(overall, list):
        for result in overall:
            if not isinstance(result, dict):
                continue
            for key in ("justification", "message", "reason"):
                value = result.get(key)
                if isinstance(value, str) and value.strip():
                    candidates.append(value)
    for candidate in candidates:
        cleaned = _clean(candidate, _NOTE_LIMIT)
        if cleaned and cleaned.lower() not in ("blocker", "blocked", "failed", "error", "unknown"):
            return cleaned
    return {
        0: "the check did not pass",
        1: "the coder stopped",
        2: "the tests did not pass",
        3: "the work was not merged",
    }[stage_index]


def _stop_stage(
    status: str,
    phase_name: str,
    blocked: bool,
    pre_failed: bool,
    pre_passed: bool,
    post_failed: bool,
    post_passed: bool,
    coder_started: bool,
    coder_done: bool,
    coder_inflight: bool,
    validator_inflight: bool,
) -> int:
    if status == "unmerged":
        return 3
    if phase_name in ("pre_execute", "pre-execute", "pre", "before_coding"):
        return 0
    if phase_name in ("execute", "executing", "coding", "code"):
        return 1
    if phase_name in ("post_execute", "post-execute", "post", "tests", "test", "validation"):
        if post_failed or not post_passed:
            return 2
        if status in _FAILURE_STATUSES or blocked:
            return 3
        return 2
    if phase_name in ("merge", "merging", "deliver", "delivery", "main"):
        return 3
    if phase_name in ("complete", "completed", "done"):
        return 3
    if pre_failed and not pre_passed:
        return 0
    if post_failed:
        return 2
    if post_passed:
        return 3 if status in _FAILURE_STATUSES or blocked else 2
    if coder_done:
        return 2
    if coder_inflight or coder_started:
        return 1
    if validator_inflight and not coder_started:
        return 0
    if status in _FAILURE_STATUSES:
        return 0
    return 0


def _stage(name: str, state: str, note: str = "") -> dict[str, str]:
    return {"name": name, "state": state, "note": note}


def _arrival(job: Path, root: Path, words: str) -> dict[str, Any]:
    state = _json_object(job, root, "state.json", _STATE_BYTES)
    status = _string(state.get("status"))

    halt_raw = state.get("halt")
    if isinstance(halt_raw, dict):
        halt = halt_raw
    elif any(key in state for key in (
        "final_decision", "halt_type", "raw_halt_type", "pre_validation",
        "post_validation", "phase",
    )):
        halt = state
    else:
        halt = {}

    pre = _phase(halt.get("pre_validation"))
    if pre is None:
        pre = _phase(state.get("pre_validation"))
    post = _phase(halt.get("post_validation"))
    if post is None:
        post = _phase(state.get("post_validation"))

    pre_passed = _phase_passed(pre)
    pre_failed = _phase_failed(pre)
    post_passed = _phase_passed(post)
    post_failed = _phase_failed(post)

    halt_status = _string(halt.get("status"))
    decision = ""
    for key in ("final_decision", "halt_type", "raw_halt_type", "status"):
        value = halt.get(key)
        if isinstance(value, str) and value.strip():
            decision = value.strip().lower()
            break
    blocked = (
        halt_status == "blocked"
        or decision in _BLOCKED_DECISIONS
        or halt_status in _BLOCKED_DECISIONS
    )
    raw_phase = _first_text(halt.get("phase"), state.get("stage"), state.get("phase"))
    phase_name = raw_phase.strip().lower().replace("-", "_")

    coder_inflight, validators = _inflight(job, root)
    validator_inflight = bool(validators)
    stdout = _stdout_text(job, root)
    stdout_started = any(marker in stdout for marker in (
        "coder dispatched", "coder returned", "coder working", "coder turn",
        "post-validating", "post-validate",
    ))
    stdout_done = any(marker in stdout for marker in (
        "coder returned", "post-validating", "post-validate",
    ))
    coder_record = _has_coder_record(state)
    coder_started = (
        coder_inflight
        or coder_record
        or stdout_started
        or phase_name in ("execute", "post_execute", "complete", "completed")
        or post is not None
        or _coder_dispatches(halt) > 0
        or status in ("completed", "unmerged")
        or (pre_passed and validator_inflight)
    )
    coder_done = (
        phase_name in ("post_execute", "complete", "completed")
        or post is not None
        or status in ("completed", "unmerged")
        or stdout_done
        or (validator_inflight and coder_started and not coder_inflight)
        or (pre_passed and validator_inflight)
    )
    if coder_inflight:
        coder_done = False

    ended_by_halt = bool(halt) and (
        halt_status in ("blocked", "completed")
        or decision in _BLOCKED_DECISIONS
        or decision in _COMPLETED_DECISIONS
        or phase_name in ("complete", "completed")
    )
    ended = status in _TERMINAL_STATUSES or ended_by_halt
    stopped = ended and (
        blocked
        or status in _FAILURE_STATUSES
        or pre_failed
        or post_failed
    )

    if ended and stopped:
        stop_index = _stop_stage(
            status, phase_name, blocked, pre_failed, pre_passed,
            post_failed, post_passed, coder_started, coder_done,
            coder_inflight, validator_inflight,
        )
        done_notes = (
            "checks passed",
            _changed_note(state, halt),
            "tests passed",
            _merged_note(state, halt),
        )
        stages = [
            _stage(name, "done", done_notes[index]) if index < stop_index
            else _stage(name, "failed", _stop_reason(stop_index, halt, state, pre, post))
            if index == stop_index
            else _stage(name, "later")
            for index, name in enumerate(STAGE_NAMES)
        ]
        return {"text": words, "stages": stages}

    if ended:
        stages = [
            _stage(STAGE_NAMES[0], "done", "checks passed"),
            _stage(STAGE_NAMES[1], "done", _changed_note(state, halt)),
            _stage(STAGE_NAMES[2], "done", "tests passed"),
            _stage(STAGE_NAMES[3], "done", _merged_note(state, halt)),
        ]
        return {"text": words, "stages": stages}

    if pre_failed and not pre_passed:
        reason = _stop_reason(0, halt, state, pre, post)
        return {
            "text": words,
            "stages": [
                _stage(STAGE_NAMES[0], "failed", reason),
                _stage(STAGE_NAMES[1], "later"),
                _stage(STAGE_NAMES[2], "later"),
                _stage(STAGE_NAMES[3], "later"),
            ],
        }

    if post_failed:
        reason = _stop_reason(2, halt, state, pre, post)
        return {
            "text": words,
            "stages": [
                _stage(STAGE_NAMES[0], "done", "checks passed"),
                _stage(STAGE_NAMES[1], "done", _changed_note(state, halt)),
                _stage(STAGE_NAMES[2], "failed", reason),
                _stage(STAGE_NAMES[3], "later"),
            ],
        }

    stages = [_stage(name, "later") for name in STAGE_NAMES]
    if not (pre_passed or coder_started or post is not None or status in ("queued", "running")):
        return {"text": words, "stages": stages}

    # Checks before coding.
    if pre_passed or coder_started or post is not None:
        stages[0] = _stage(STAGE_NAMES[0], "done", "checks passed")
    else:
        name = next((item for item in validators if item), "")
        note = f"running {name}" if name else "checks are running"
        stages[0] = _stage(STAGE_NAMES[0], "now", _clean(note))
        return {"text": words, "stages": stages}

    # Writing the code.
    if coder_done:
        stages[1] = _stage(STAGE_NAMES[1], "done", _changed_note(state, halt))
    else:
        editing = _editing_file(state)
        note = f"editing {editing}" if editing else "the coder is working"
        stages[1] = _stage(STAGE_NAMES[1], "now", _clean(note))
        return {"text": words, "stages": stages}

    # Tests and acceptance.
    if post_passed:
        stages[2] = _stage(STAGE_NAMES[2], "done", "tests passed")
    else:
        name = next((item for item in validators if item), "")
        note = f"running {name}" if name else "checks are running"
        stages[2] = _stage(STAGE_NAMES[2], "now", _clean(note))
        return {"text": words, "stages": stages}

    # Merging into main.
    if status == "running":
        stages[3] = _stage(STAGE_NAMES[3], "now", "merging into main")
    return {"text": words, "stages": stages}


def read_arrival(project: str | Path) -> dict[str, Any] | None:
    """Return the newest task's words and four stages, or None without one."""
    try:
        project_path = Path(project).expanduser()
        root = (project_path / ".snodo").resolve(strict=True)
        jobs_dir = _inside(root / "jobs", root)
        if jobs_dir is None or not jobs_dir.is_dir():
            return None
        for job in _jobs(root):
            if job.parent != jobs_dir or not job.is_dir():
                continue
            meta = _metadata(job, root)
            if not meta or meta.get("queue_run"):
                continue
            words = _task_words(meta)
            if words is None:
                continue
            return _arrival(job, root, words)
        return None
    except Exception:
        return None
