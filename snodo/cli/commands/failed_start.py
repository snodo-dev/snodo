"""Record a halt when a task cannot start.

FILE: snodo/cli/commands/failed_start.py

The two exits in ``_execute_task`` that return before the engine runs — no
worktree, or no graph — are failures of the task's environment, not verdicts
about its work. They write the same ``halt`` audit event and halt payload the
engine writes for its own environment halts, so the plan layer records the
task ``errored`` and the cloud and live view learn the reason.
"""

import logging
from pathlib import Path

_logger = logging.getLogger(__name__)

_HALT_TYPE = "environment_error"
_MAX_REASON_CHARS = 500


def _one_line_reason(text: str) -> str:
    """Collapse an error message to one line and bound its length."""
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= _MAX_REASON_CHARS:
        return collapsed
    return collapsed[: _MAX_REASON_CHARS - 1] + "…"


def _worktree_reason(failure: Exception) -> str:
    """Return the error text ``report_setup_failure`` prints, on one line."""
    from snodo.infrastructure.environment import EnvironmentPrepError
    from snodo.infrastructure.worktree import WorktreeIsolationError

    if isinstance(failure, (EnvironmentPrepError, WorktreeIsolationError)):
        return _one_line_reason(str(failure))
    return _one_line_reason(f"Worktree creation failed: {failure}")


def _halt_event(task, reason: str, project_root: str, job_id, session_id) -> dict:
    """Build the engine-shaped ``halt`` audit event for a failed start."""
    from snodo.infrastructure.cloud_sync import task_usage_records

    try:
        usage = task_usage_records(project_root, task.id)
    except Exception as exc:  # noqa: BLE001 — telemetry never blocks the halt
        _logger.debug("Could not read task usage for %s: %s", task.id, exc)
        usage = []
    data = {
        "op": "halt",
        "task_ref": task.id,
        "reason": reason,
        "blocker_validators": [],
        "halt_type": _HALT_TYPE,
        "raw_halt_type": _HALT_TYPE,
        "usage": usage,
    }
    if getattr(task, "plan_name", None):
        data["plan_name"] = task.plan_name
        data["plan_wave"] = getattr(task, "plan_wave", None)
    if job_id:
        data["job_id"] = job_id
    if session_id:
        data["session_id"] = session_id
    return data


def _halt_payload(task, reason: str) -> dict:
    """Build the engine-shaped halt payload persisted to job and session."""
    from snodo.engine.nodes.writeback import _build_hint

    try:
        hint = _build_hint(
            _HALT_TYPE, _HALT_TYPE, "pre_execute", None, reason=reason,
        )
    except Exception as exc:  # noqa: BLE001 — the reason still reaches the record
        _logger.debug("Could not build halt hint for %s: %s", task.id, exc)
        hint = f"This halt is about the execution environment, not about the task: {reason}"
    return {
        "status": "blocked",
        "halt_type": _HALT_TYPE,
        "final_decision": _HALT_TYPE,
        "raw_halt_type": _HALT_TYPE,
        "reason": reason,
        "task_id": task.id,
        "task_spec": getattr(task, "root_spec", None) or task.spec,
        "iteration": 0,
        "change_size": None,
        "current_mode": None,
        "phase": "pre_execute",
        "coder": None,
        "coder_model": None,
        "coder_binary": None,
        "coder_version": None,
        "judging_model": None,
        "validator_results": [],
        "attempts": {"total": 0, "coder_dispatches": 0, "history": []},
        "policy_decision": None,
        "hint": hint,
        "pre_validation": None,
        "post_validation": None,
        "spec_authoring": None,
        "blocker_reason": reason,
        "artifacts_count": 0,
    }


def _store_job_halt(project_root: str, job_id, payload: dict) -> None:
    if not job_id:
        return
    job_dir = Path(project_root) / ".snodo" / "jobs" / job_id
    if not job_dir.is_dir():
        return
    from snodo.infrastructure.state import atomic_update_json

    def _update(state: dict) -> None:
        state["halt"] = payload
        findings = payload.get("findings")
        if findings is not None:
            state["findings"] = findings

    atomic_update_json(job_dir, "state.json", _update, strict=True)


def _store_task_halt(project_root: str, task_id: str, payload: dict) -> None:
    task_dir = Path(project_root) / ".snodo" / "tasks" / task_id
    if not task_dir.is_dir():
        return
    from snodo.infrastructure.state import atomic_update_json

    atomic_update_json(
        task_dir, "state.json", lambda state: state.update({"halt": payload}),
        strict=True,
    )


def _store_session_halt(session_manager, session_id, task_id: str, payload: dict) -> None:
    if not session_manager or not session_id:
        return
    session = session_manager.load_session(session_id)
    halt = session.checkpoint.decisions.get("halt", {})
    if not isinstance(halt, dict):
        halt = {}
    wire_payload = dict(payload)
    wire_payload.pop("output_tail", None)
    halt[task_id] = wire_payload
    session_manager.update_decision(session_id, "halt", halt)


def _request_live_push(project_root: str, session_id, audit_log) -> None:
    """Tell the live view the task halted, as the engine's halt does."""
    from snodo.infrastructure import cloud_liveness

    log_path = getattr(audit_log, "log_path", None)
    if (getattr(cloud_liveness, "_ARMED", False)
            and isinstance(log_path, (str, Path)) and log_path):
        # The audit listener armed in this process already requested the push
        # when the halt event was appended.
        return
    if session_id:
        cloud_liveness.request_liveness_push(session_id, project_root, force=True)
    else:
        cloud_liveness.note_transition(project_root, force=True)


def record_failed_start(
    project_root: str,
    task,
    reason: str,
    *,
    audit_log=None,
    session_manager=None,
    session_id=None,
    job_id=None,
) -> None:
    """Record a failed start without ever hiding the original failure."""
    clean_reason = _one_line_reason(reason)
    try:
        payload = _halt_payload(task, clean_reason)
    except Exception as exc:  # noqa: BLE001 — recording is best effort
        _logger.warning(
            "Could not build halt payload for failed start of task %s: %s",
            getattr(task, "id", "?"), exc,
        )
        payload = None

    try:
        if audit_log is not None:
            audit_log.append_event(
                "halt",
                _halt_event(task, clean_reason, project_root, job_id, session_id),
            )
    except Exception as exc:  # noqa: BLE001 — recording is best effort
        _logger.warning(
            "Could not record halt event for failed start of task %s: %s",
            task.id, exc,
        )

    if payload is not None:
        try:
            _store_job_halt(project_root, job_id, payload)
        except Exception as exc:  # noqa: BLE001 — recording is best effort
            _logger.warning(
                "Could not store halt in job state for task %s: %s", task.id, exc,
            )
        try:
            _store_task_halt(project_root, task.id, payload)
        except Exception as exc:  # noqa: BLE001 — recording is best effort
            _logger.warning(
                "Could not store halt in task state for task %s: %s", task.id, exc,
            )
        try:
            _store_session_halt(session_manager, session_id, task.id, payload)
        except Exception as exc:  # noqa: BLE001 — recording is best effort
            _logger.warning(
                "Could not store halt in session for task %s: %s", task.id, exc,
            )

    try:
        _request_live_push(project_root, session_id, audit_log)
    except Exception as exc:  # noqa: BLE001 — recording is best effort
        _logger.warning(
            "Could not request live push for failed start of task %s: %s",
            task.id, exc,
        )


def fail_worktree_start(
    args, task, project_root, audit_log, session_manager, session_id, job_id,
    failure, existing_wt, checkpointer,
) -> int:
    """Report, record, and return the failed-worktree exit."""
    from snodo.infrastructure.worktree import report_setup_failure

    report_setup_failure(task.id, failure, audit_log, bool(existing_wt))
    audit_log = getattr(args, "audit_log", None)
    record_failed_start(
        project_root, task, _worktree_reason(failure),
        audit_log=audit_log, session_manager=session_manager,
        session_id=session_id, job_id=job_id,
    )
    if checkpointer:
        from snodo.cli.commands.run_cmd import _close_checkpointer
        _close_checkpointer(checkpointer)
    return 1


def fail_graph_start(
    args, task, project_root, workspace_id, worktree_path_val, reason,
    audit_log, session_manager, session_id, job_id, checkpointer,
) -> int:
    """Record the failed-graph exit and perform its worktree cleanup."""
    from snodo.cli.commands.launch_base import _print_worktree_retained
    from snodo.infrastructure.worktree import remove_worktree

    record_failed_start(
        project_root, task, reason or "Failed to build graph",
        audit_log=audit_log, session_manager=session_manager,
        session_id=session_id, job_id=job_id,
    )
    if worktree_path_val and not getattr(args, "retain_worktree", False):
        remove_worktree(project_root, workspace_id)
    elif worktree_path_val:
        _print_worktree_retained(project_root, task, worktree_path_val)
    if checkpointer:
        from snodo.cli.commands.run_cmd import _close_checkpointer
        _close_checkpointer(checkpointer)
    return 1
