"""MCP handlers for the queue commands in ADR 053."""

import json
import os
import socket
from pathlib import Path
from typing import Any

from snodo.infrastructure.process_identity import process_identity_matches
from snodo.mcp.watch_instruction import watch_command_instruction


_ACTIVE_RUN_STATUSES = {"queued", "running", "in_progress"}
_SETTLED_RUN_STATUSES = {
    "completed", "merged", "failed", "cancelled", "unmerged", "blocked", "errored",
}


def _read_json_object(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _process_record_is_running(state: dict, identity_matches=None) -> bool:
    """Return whether a run record is live, or too uncertain to start it again.

    A missing process start time is not proof of a live run, but a live PID
    without that identity is also not proof that the PID was reused. Signal 0
    settles only the definite-dead case; the existing start-time comparison
    settles the reused-PID case when the record has the identity fields.
    """
    raw_status = state.get("status")
    status = str(raw_status) if raw_status is not None else ""
    if status in _SETTLED_RUN_STATUSES or status == "pending":
        return False
    if status and status not in _ACTIVE_RUN_STATUSES:
        return True
    if not status and state.get("completed_at") is not None:
        return False

    host = state.get("process_host")
    if host is not None and host != socket.gethostname():
        # A local PID says nothing about a process on another machine.
        return True
    pid = state.get("pid")
    started_at = state.get("process_started_at")
    if started_at is not None:
        if identity_matches is None:
            identity_matches = process_identity_matches
        try:
            matches = identity_matches(pid, started_at, host)
        except Exception:  # noqa: BLE001 — an inconclusive probe must not start twice
            matches = None
        if matches is not None:
            return bool(matches)

    # Identity cannot answer (or the record predates identity tracking). Signal
    # 0 can still prove that the process is gone; an existing PID remains
    # uncertain rather than being mistaken for this run.
    try:
        os.kill(int(pid), 0)
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        pass
    except (TypeError, ValueError, OSError):
        return True
    return True


def _job_matches_plan(task: object, plan_name: str, candidates: set[str]) -> bool:
    if not isinstance(task, dict):
        return False
    task_id = task.get("task_id") or task.get("retry_task_id")
    references = [
        task.get(key) for key in ("plan_name", "task_plan", "plan") if task.get(key)
    ]
    if references:
        return plan_name in {str(reference) for reference in references}
    return task_id is not None and str(task_id) in candidates


def _job_task_id(task: dict) -> str | None:
    task_id = task.get("task_id") or task.get("retry_task_id")
    return str(task_id) if task_id is not None else None


def plan_is_running(
    project_root: str | Path, plan_name: str, *, identity_matches=None,
) -> bool:
    """Whether *plan_name* has a live run or an unanswerable run record.

    Task status is only a hint. A crashed run leaves ``in_progress`` behind,
    so the task and job records must answer whether their processes still
    exist. An active status with no usable record remains conservative: the
    queue must not start a second copy when it cannot establish that the old
    one is gone.
    """
    root = Path(project_root)
    plan_dir = root / ".snodo" / "plans" / plan_name
    plan_status = plan_dir / "status.json"
    status = _read_json_object(plan_status) or {}
    task_statuses = status.get("tasks", {})
    if not isinstance(task_statuses, dict):
        task_statuses = {}
    status_by_id = {str(task_id): value for task_id, value in task_statuses.items()}
    task_ids = set(status_by_id)
    try:
        import yaml

        plan_data = yaml.safe_load((plan_dir / "plan.yml").read_text(encoding="utf-8")) or {}
        for wave in plan_data.get("waves", []):
            for task_id in wave.get("tasks", []):
                task_ids.add(str(task_id))
    except Exception:  # noqa: BLE001 — plan metadata is only a hint
        task_ids = set(task_ids)

    def status_value(task_id):
        value = status_by_id.get(task_id)
        return value.get("status") if isinstance(value, dict) else value

    active_tasks = {
        task_id for task_id in task_ids
        if status_value(task_id) in {"running", "in_progress"}
    }
    candidates = set(task_ids)
    unresolved_tasks = set(active_tasks)

    # Foreground plan runs have no plan-level job. Their task records carry
    # the process identity. Read the tasks named by the plan: terminal records
    # are not live, while a genuinely live process still protects against a
    # duplicate. An active status makes a missing record unresolved; a missing
    # status does not make every pending task look live.
    for task_id in candidates:
        state = _read_json_object(root / ".snodo" / "tasks" / task_id / "state.json")
        if state is None:
            continue
        unresolved_tasks.discard(task_id)
        if _process_record_is_running(state, identity_matches):
            return True

    jobs_dir = root / ".snodo" / "jobs"
    if jobs_dir.exists():
        try:
            from snodo.jobs import JobError, JobManager

            manager = JobManager(str(root))
            # The plan's own record is the cutoff for jobs that could still be
            # live: a job folder older than the last plan status write is
            # historical. Directory metadata is cheap to read and lets us avoid
            # opening task or state files for finished history. Do not use
            # list_jobs(): its reconciliation probes processes and may rewrite
            # state of unrelated jobs merely because they were displayed.
            cutoff = None
            for marker in (plan_status, plan_dir / "plan.yml", plan_dir):
                try:
                    cutoff = marker.stat().st_mtime
                    break
                except OSError:
                    continue

            for entry in jobs_dir.iterdir():
                if not entry.is_dir() or not entry.name.startswith("j_"):
                    continue
                try:
                    if cutoff is not None:
                        if entry.stat().st_mtime < cutoff:
                            continue
                        state_path = entry / "state.json"
                        try:
                            if state_path.stat().st_mtime < cutoff:
                                continue
                        except OSError:
                            pass
                    task = manager._load_task(entry)
                    if not _job_matches_plan(task, plan_name, candidates):
                        continue
                    state = manager._load_state(entry)
                except (JobError, json.JSONDecodeError, OSError, ValueError, TypeError):
                    continue
                if not isinstance(state, dict):
                    continue
                if isinstance(task, dict):
                    task_id = _job_task_id(task)
                    if task_id is None:
                        unresolved_tasks.clear()
                    else:
                        unresolved_tasks.discard(task_id)
                if _process_record_is_running(state, identity_matches):
                    return True
        except (ValueError, OSError):
            pass

    # No record at all means there is no run to protect. An active status with
    # an unreadable/missing task record is different: liveness is unknown.
    return bool(unresolved_tasks)


class QueueToolHandler:
    """Expose CLI-equivalent queue operations to MCP callers."""

    def __init__(self, project_root: str):
        self.project_root = Path(project_root)

    @staticmethod
    def _error(message: str):
        from snodo.mcp.server import MCPError

        raise MCPError(message)

    def handle_queue_list(self, _arguments: dict) -> dict:
        from snodo.infrastructure.queue_store import QueueError, QueueStore

        try:
            queues = QueueStore(self.project_root).list_queues()
            return {
                "queues": {
                    name: [{"name": plan, "status": self._plan_status(plan)} for plan in plans]
                    for name, plans in queues.items()
                }
            }
        except (QueueError, OSError, ValueError) as exc:
            self._error(str(exc))

    def handle_queue_create(self, arguments: dict) -> dict:
        from snodo.infrastructure.queue_store import QueueError, QueueStore

        name = str(arguments.get("name") or "")
        try:
            QueueStore(self.project_root).create_queue(name)
        except (QueueError, OSError, ValueError) as exc:
            self._error(str(exc))
        return {"ok": True, "queue": name}

    def handle_queue_move(self, arguments: dict) -> dict:
        from snodo.infrastructure.queue_store import QueueError, QueueStore

        plan = str(arguments.get("plan") or "")
        front = bool(arguments.get("front", False))
        before = arguments.get("before")
        after = arguments.get("after")
        queue = arguments.get("queue")
        try:
            store = QueueStore(self.project_root)
            if self._is_plan_running(plan):
                raise QueueError(f"Cannot move plan while it is running: {plan}")
            source = next((name for name, plans in store.list_queues().items() if plan in plans), None)
            store.move(plan, queue=queue, front=front, before=before, after=after)
        except (QueueError, OSError, ValueError) as exc:
            self._error(str(exc))
        return {
            "ok": True,
            "plan": plan,
            "queue": queue or source,
            "position": "front" if front else ("before" if before else "after" if after else "back"),
            "anchor": before or after,
        }

    def handle_queue_remove(self, arguments: dict) -> dict:
        from snodo.infrastructure.queue_store import QueueError, QueueStore

        plan = str(arguments.get("plan") or "")
        try:
            store = QueueStore(self.project_root)
            source_queue = next(
                (name for name, plans in store.list_queues().items() if plan in plans),
                None,
            )
            if source_queue is None:
                raise QueueError(f"Plan is not queued: {plan}")
            if self._is_plan_running(plan):
                raise QueueError(f"Cannot remove plan while it is running: {plan}")
            store.remove(plan)
        except (QueueError, OSError, ValueError) as exc:
            self._error(str(exc))
        return {"ok": True, "plan": plan, "queue": source_queue}

    def handle_queue_validate(self, arguments: dict) -> dict:
        from snodo.infrastructure.queue_validation import build_validation_report

        try:
            return build_validation_report(self.project_root, arguments.get("queue"))
        except (OSError, ValueError) as exc:
            self._error(str(exc))

    def handle_queue_run(self, arguments: dict) -> dict:
        """Submit the same queue CLI operation as a background job."""
        from snodo.infrastructure.queue_store import QueueError, QueueStore
        from snodo.jobs import JobError, JobManager
        from snodo.jobs.runner import base_branch_from_arguments
        from snodo.protocols import load_protocol

        try:
            base_branch = base_branch_from_arguments(arguments)
        except ValueError as exc:
            self._error(str(exc))

        queue_names = arguments.get("queues")
        all_queues = bool(arguments.get("all", False))
        parallel_run = arguments.get("parallel_run")
        if parallel_run is not None and (not isinstance(parallel_run, int) or isinstance(parallel_run, bool) or parallel_run < 1):
            self._error("--parallel-run must be at least 1")
        protocol_path = str(arguments.get("protocol") or ".snodo/protocol.yml")
        protocol = load_protocol(Path(protocol_path) if Path(protocol_path).is_absolute() else self.project_root / protocol_path)
        if not protocol:
            self._error(f"Could not load protocol: {protocol_path}")
        try:
            names = QueueStore(self.project_root).list_queues()
            if all_queues:
                if queue_names:
                    raise QueueError("Specify queue names or --all, not both")
                selected = list(names)
            else:
                selected = [part.strip() for part in queue_names.split(",")] if queue_names else ["default"]
                if any(not name for name in selected):
                    raise QueueError("Queue names must not be empty")
                if len(selected) != len(set(selected)):
                    raise QueueError("A queue may be specified only once")
                for name in selected:
                    if name not in names:
                        raise QueueError(f"Queue does not exist: {name}")
        except QueueError as exc:
            self._error(str(exc))

        task_args: dict[str, Any] = {
            "queue_run": True,
            "description": f"Run queue(s): {', '.join(selected)}",
            "queues": queue_names,
            "all": all_queues,
            "non_blocking": arguments.get("non_blocking"),
            "parallel_run": parallel_run,
            "protocol": protocol_path,
            "mock": bool(arguments.get("mock", False)),
            "cwd": str(self.project_root),
        }
        if base_branch is not None:
            task_args["base_branch"] = base_branch
        try:
            job_id = JobManager(str(self.project_root)).submit(task_args)
        except (JobError, ValueError, OSError) as exc:
            self._error(f"Failed to start queue run: {exc}")
        return {
            "status": "accepted",
            "job_id": job_id,
            "queues": selected,
            "instruction": (
                "Queue run started. Poll get_job_status(job_id) until it completes; "
                "inspect output with get_job_logs(job_id).\n\n"
                + watch_command_instruction(job_id)
            ),
        }

    def _plan_status(self, plan_name: str) -> str:
        """Derive aggregate status from the plan and its recorded task statuses."""
        plan_dir = self.project_root / ".snodo" / "plans" / plan_name
        try:
            import yaml

            plan = yaml.safe_load((plan_dir / "plan.yml").read_text(encoding="utf-8")) or {}
            status_path = plan_dir / "status.json"
            status_data = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
            task_statuses = status_data.get("tasks", {})
            statuses = []
            for wave in plan.get("waves", []):
                for task in wave.get("tasks", []):
                    value = task_statuses.get(str(task), "pending")
                    if isinstance(value, dict):
                        value = value.get("status", "pending")
                    value = str(value)
                    statuses.append({"running": "in_progress", "failed": "errored", "merged": "completed"}.get(value, value))
        except (OSError, ValueError, TypeError, AttributeError):
            return "unknown"
        if not statuses:
            return "pending"
        for status in ("errored", "blocked", "unmerged", "in_progress"):
            if status in statuses:
                return status
        return "completed" if all(status == "completed" for status in statuses) else "pending"

    def _is_plan_running(self, plan_name: str) -> bool:
        """Use the same process-aware liveness rule as the CLI."""
        return plan_is_running(self.project_root, plan_name)

    def tool_handlers(self) -> dict:
        return {
            "queue_list": self.handle_queue_list,
            "queue_create": self.handle_queue_create,
            "queue_move": self.handle_queue_move,
            "queue_remove": self.handle_queue_remove,
            "queue_validate": self.handle_queue_validate,
            "queue_run": self.handle_queue_run,
        }
