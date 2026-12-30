"""Child process wrapper for background jobs.

FILE: snodo/jobs/wrapper.py

Invoked as: python -m snodo.jobs.wrapper <job_dir> run "task" [--flags...]

Runs the snodo CLI as a subprocess with the provided arguments, then writes
final status + exit_code to state.json. The CLI is invoked as a subprocess
rather than imported in-process so the mcp layer (snodo.jobs) does not depend
on the app layer (snodo.cli).
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from snodo.infrastructure.atomic_json import atomic_write_json
from snodo.infrastructure import settle_records as _settle_records_module
from snodo.infrastructure.state import atomic_update_json

_logger = logging.getLogger(__name__)

_settle_finished_records_default = _settle_records_module.settle_finished_records
settle_finished_records = _settle_finished_records_default

_TERMINAL_STATUSES = {"completed", "failed", "cancelled", "unmerged"}
_JOB_WRAPPER_ROLE = "job wrapper"


def _telemetry_failure(operation: str, exc: BaseException) -> None:
    """Log a swallowed telemetry failure without exposing exporter detail."""
    _logger.debug(
        "job wrapper telemetry %s failed (%s)", operation, type(exc).__name__
    )


def _register_audit_listener() -> None:
    """Register the audit-derived telemetry listener when telemetry is on."""
    try:
        from snodo.infrastructure.telemetry_audit import register_audit_listener

        register_audit_listener()
    except Exception as exc:
        _telemetry_failure("register audit listener", exc)


def _start_telemetry() -> None:
    """Initialise telemetry for this wrapper; never fail the job."""
    try:
        from snodo.infrastructure import telemetry

        if telemetry.init_telemetry(_JOB_WRAPPER_ROLE):
            _register_audit_listener()
    except Exception as exc:
        _telemetry_failure("init", exc)


def _flush_telemetry() -> None:
    """Flush pending telemetry before the wrapper exits; never raise."""
    try:
        from snodo.infrastructure import telemetry

        telemetry.flush_telemetry()
    except Exception as exc:
        _telemetry_failure("flush", exc)


def _resolve_job_type(state: dict, task_data: dict) -> str:
    value = state.get("job_type") if isinstance(state, dict) else None
    if not value:
        if task_data.get("plan_name"):
            value = "plan"
        elif task_data.get("queue_run"):
            value = "queue"
    value = str(value or "task").strip().lower()
    return value if value in {"plan", "queue", "task"} else "other"


def _record_job_finished(
    state: dict,
    job_id: str,
    task_data: dict,
    fallback_task_id: str | None,
) -> None:
    """Record terminal job metrics and one structured log record.

    Called after the terminal state write has succeeded, so a telemetry fault
    can never perturb job state or the wrapper's exit code.
    """
    try:
        from snodo.infrastructure import telemetry

        if not telemetry.is_enabled():
            return
    except Exception as exc:
        _telemetry_failure("enabled check", exc)
        return

    status = str(state.get("status") or "unknown")
    job_type = _resolve_job_type(state, task_data)
    attributes = {"role": "job_wrapper", "outcome": status}
    plan = task_data.get("plan_name") or task_data.get("task_plan")
    task = (
        task_data.get("task_id")
        or task_data.get("retry_task_id")
        or task_data.get("retry")
        or fallback_task_id
    )
    wave = task_data.get("wave")
    if wave is None:
        wave = task_data.get("task_wave")

    started_at = state.get("started_at")
    completed_at = state.get("completed_at")
    duration_ms = None
    if (
        isinstance(started_at, (int, float))
        and not isinstance(started_at, bool)
        and isinstance(completed_at, (int, float))
        and not isinstance(completed_at, bool)
    ):
        duration_ms = max(0.0, (float(completed_at) - float(started_at)) * 1000.0)

    fields = {
        "job_id": job_id,
        "job_type": job_type,
        "plan": plan,
        "task": task,
        "wave": wave,
        "status": status,
        "exit_code": state.get("exit_code"),
    }
    if duration_ms is not None:
        fields["duration_ms"] = duration_ms

    try:
        telemetry.record_counter(
            f"snodo.jobs.{job_type}.finished", 1, attributes
        )
    except Exception as exc:
        _telemetry_failure("record counter", exc)
    try:
        telemetry.record_duration(
            f"snodo.jobs.{job_type}.duration", duration_ms, attributes
        )
    except Exception as exc:
        _telemetry_failure("record duration", exc)
    try:
        telemetry.record_log("job.finished", fields)
    except Exception as exc:
        _telemetry_failure("record log", exc)


def _save_state(job_dir: str, state: dict) -> None:
    """Atomically write state.json for fixtures and initialization."""
    atomic_write_json(os.path.join(job_dir, "state.json"), state)


def _update_state(job_dir: str, updater) -> dict:
    """Apply a serialized read-modify-write to state.json."""
    updated = {}

    def apply(state: dict) -> None:
        updater(state)
        updated.update(state)

    atomic_update_json(job_dir, "state.json", apply, strict=True)
    return updated


def _load_state(job_dir: str) -> dict:
    """Load current state.json."""
    state_path = os.path.join(job_dir, "state.json")
    with open(state_path) as f:
        return json.load(f)


def main():
    """Entry point for the wrapper subprocess."""
    if len(sys.argv) < 3:
        print("Usage: python -m snodo.jobs.wrapper <job_dir> run <args...>", file=sys.stderr)
        sys.exit(2)

    job_dir = sys.argv[1]
    argv = sys.argv[2:]  # Everything after job_dir goes to snodo CLI

    _start_telemetry()
    try:
        exit_code = _run_job(job_dir, argv)
    finally:
        _flush_telemetry()
    sys.exit(exit_code)


def _settle_old_records(project_root: str, settle=None) -> None:
    """Settle this project's old running task records; never disturb the job."""
    try:
        fn = settle or settle_finished_records
        if (
            fn is _settle_finished_records_default
            and _settle_records_module.settle_finished_records
            is not _settle_finished_records_default
        ):
            fn = _settle_records_module.settle_finished_records
        fn(project_root)
    except Exception as exc:  # noqa: BLE001 - record cleanup never changes a job
        _logger.debug("Could not settle finished task records: %s", exc)


def settle_records_in_background(project_root: str, settle=None) -> None:
    """Settle old task records off the caller's start path; never raise."""
    try:
        threading.Thread(
            target=_settle_old_records,
            args=(project_root, settle),
            name="snodo-settle-records",
            daemon=True,
        ).start()
    except Exception as exc:  # noqa: BLE001 - record cleanup never stops serve
        _logger.debug("Could not start task record settlement: %s", exc)


def _run_job(job_dir: str, argv: list[str]) -> int:
    """Run the wrapped CLI command and write its terminal job state."""
    # Export job_id + project_root so the engine can write to job state.json
    os.environ["SNODO_JOB_ID"] = Path(job_dir).name
    os.environ["SNODO_PROJECT_ROOT"] = str(Path(job_dir).parent.parent.parent)
    _settle_old_records(os.environ["SNODO_PROJECT_ROOT"])

    # Export worktree_path if the job was set up with one, mark a plan-run job
    # distinctly, and resolve the task identity through the same function that
    # submit() used to name the worktree. The wrapper must not derive the name
    # on its own: two call sites computing it is how creation and teardown came
    # apart and left debris behind a clean merge (Fixes #276).
    job_id = Path(job_dir).name
    task_id = None
    task_data: dict = {}
    try:
        task_path = Path(job_dir) / "task.json"
        if task_path.exists():
            import json as _json
            from snodo.jobs import resolve_task_identity
            task_data = _json.loads(task_path.read_text())
            wt = task_data.get("worktree_path")
            if wt:
                os.environ["SNODO_WORKTREE_PATH"] = wt
            # Queue jobs run their plans inline just like plan-run jobs: the
            # enclosing job id must not replace each wave task's identity.
            if task_data.get("plan_name") or task_data.get("queue_run"):
                os.environ["SNODO_PLAN_JOB"] = "1"
            else:
                os.environ.pop("SNODO_PLAN_JOB", None)
            if task_data.get("task_plan"):
                os.environ["SNODO_TASK_PLAN"] = str(task_data["task_plan"])
            else:
                os.environ.pop("SNODO_TASK_PLAN", None)
            if task_data.get("task_wave") is not None:
                os.environ["SNODO_TASK_PLAN_WAVE"] = str(task_data["task_wave"])
            else:
                os.environ.pop("SNODO_TASK_PLAN_WAVE", None)
            if task_data.get("trigger"):
                os.environ["SNODO_PLAN_TRIGGER"] = str(task_data["trigger"])
            else:
                os.environ.pop("SNODO_PLAN_TRIGGER", None)
            if task_data.get("queue"):
                os.environ["SNODO_PLAN_QUEUE"] = str(task_data["queue"])
            else:
                os.environ.pop("SNODO_PLAN_QUEUE", None)
            if task_data.get("benchmark"):
                os.environ["SNODO_BENCHMARK"] = "1"
            else:
                os.environ.pop("SNODO_BENCHMARK", None)
            task_id = resolve_task_identity(task_data, job_id)
    except Exception as e:
        _logger.debug("Failed to set SNODO_WORKTREE_PATH from task.json: %s", e)

    # Load current state and mark as running
    def mark_running(state: dict) -> None:
        if state.get("status") not in _TERMINAL_STATUSES:
            state["status"] = "running"
            state["pid"] = os.getpid()
            state["started_at"] = time.time()

    _update_state(job_dir, mark_running)

    exit_code = 1
    wrapper_error = None
    try:
        cmd = [sys.executable, "-m", "snodo", *argv]
        # Preserve the job context assembled above for the task CLI handoff.
        proc = subprocess.run(cmd, check=False)  # noqa: S603 - argv list (no shell); argv are single CLI elements from the job's task spec, never shell-interpreted

        exit_code = proc.returncode
    except Exception as e:
        print(f"Job wrapper error: {e}", file=sys.stderr)
        wrapper_error = str(e)
        exit_code = 1
    finally:
        # Belt-and-suspenders cleanup on success only. A failed task keeps its
        # worktree for inspection (the CLI already tears down a cleanly
        # completed task), so the wrapper must not delete the evidence.
        if exit_code == 0 and task_id:
            wt = os.environ.get("SNODO_WORKTREE_PATH")
            if wt:
                try:
                    from snodo.infrastructure.worktree import teardown_task_worktree
                    project_root = str(Path(job_dir).parent.parent.parent)
                    teardown_task_worktree(
                        project_root, task_id, task_data.get("task_plan")
                    )
                except Exception as e:
                    _logger.debug("Failed to tear down worktree for completed job %s: %s", job_id, e)

    # Write final state
    if exit_code == 0:
        status = "completed"
    elif exit_code == 2:
        status = "unmerged"
    else:
        status = "failed"
    terminal_written = False

    def write_final(state: dict) -> None:
        nonlocal terminal_written
        if state.get("status") in _TERMINAL_STATUSES:
            return
        state["status"] = status
        state["exit_code"] = exit_code
        state["completed_at"] = time.time()
        if wrapper_error:
            state["error"] = f"Job wrapper error: {wrapper_error}"
        terminal_written = True

    updated_state = _update_state(job_dir, write_final)
    if terminal_written:
        _record_job_finished(updated_state, job_id, task_data, task_id)
        _note_final_state(str(Path(job_dir).parent.parent.parent))
    return exit_code


def _note_final_state(project_root: str) -> None:
    """Report the terminal job state to cloud liveness; never disturb the job.

    This runs after the final state is on disk so the forced snapshot carries
    the settled job rather than a stale ``running`` record. With cloud sync
    off ``note_transition`` makes no network call, and its bounded exit wait
    is the only possible delay.
    """
    try:
        from snodo.infrastructure import cloud_liveness

        cloud_liveness.note_transition(project_root, force=True)
    except Exception as exc:  # noqa: BLE001 — liveness never changes job state or exit code
        _logger.debug("Liveness note after final job state skipped: %s", exc)


if __name__ == "__main__":
    main()
