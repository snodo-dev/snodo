"""Plan execution helpers for the snodo run command.

Extracted from cli/commands/run_cmd.py to isolate plan execution logic.
"""

import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

from snodo.core.interfaces import Task
from snodo.config import ConfigManager, provider_env
from snodo.coder_model_selection import format_coder_model_log_line, resolve_coder_model_with_source, select_coder_model_with_source
from snodo.infrastructure.state import read_state
from snodo.cli.commands import load_protocol
from snodo.cli.commands import followup
from snodo.cli.commands.plan_delivery import (
    _remote_branch_matches as _remote_branch_matches_impl,
    deliver_healthy_plan_wave, filter_plan_waves, verify_queue_merge_head,
)

from snodo.cli.commands.plan_format import _format_duration, _format_timestamp
from snodo.cli.commands.plan_integration import refresh_plan_integration

_verify_queue_merge_head = verify_queue_merge_head
_remote_branch_matches = _remote_branch_matches_impl

_logger = logging.getLogger(__name__)


def _fixture_tree_identity(fixture: Path) -> str:
    """Return the identity of the committed tree supplied as a fixture."""
    result = subprocess.run(  # noqa: S603 - fixed git argv; fixture path is one argument
        ["git", "-C", str(fixture), "ls-tree", "-r", "--full-tree", "-z", "HEAD"],  # noqa: S607 - git resolved from PATH by design
        capture_output=True,
        check=True,
    )
    return hashlib.sha256(result.stdout).hexdigest()


def _run_fixture(args) -> int:
    """Run a plan in a disposable clone of an external benchmark fixture.

    The fixture is deliberately a clean Git repository rather than a plan
    format extension. Its committed tree is the starting state; the source is
    never used as the execution directory and therefore cannot be mutated.
    """
    source = Path(args.fixture).expanduser().resolve()
    if not source.is_dir() or not (source / ".git").exists():
        print(f"Error: benchmark fixture is not a Git repository: {source}", file=sys.stderr)
        return 1
    try:
        status = subprocess.run(  # noqa: S603 - fixed git argv; fixture path is one argument
            ["git", "-C", str(source), "status", "--porcelain"],  # noqa: S607 - git resolved from PATH by design
            capture_output=True, text=True, check=True,
        )
        identity = _fixture_tree_identity(source)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Error: could not inspect benchmark fixture {source}: {exc}", file=sys.stderr)
        return 1
    if status.stdout:
        print("Error: benchmark fixture must have a clean working tree", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="snodo-benchmark-") as directory:
        clone = Path(directory) / "fixture"
        try:
            subprocess.run(  # noqa: S603 - fixed git argv; source and clone are path arguments
                ["git", "clone", "--no-hardlinks", "--quiet", str(source), str(clone)],  # noqa: S607 - git resolved from PATH by design
                check=True, capture_output=True, text=True,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"Error: could not clone benchmark fixture: {exc}", file=sys.stderr)
            return 1

        old_cwd = Path.cwd()
        old_root = os.environ.get("SNODO_PROJECT_ROOT")
        os.chdir(clone)
        os.environ["SNODO_PROJECT_ROOT"] = str(clone)
        try:
            return _run_plan(args, fixture_identity=identity)
        finally:
            os.chdir(old_cwd)
            if old_root is None:
                os.environ.pop("SNODO_PROJECT_ROOT", None)
            else:
                os.environ["SNODO_PROJECT_ROOT"] = old_root


def _evaluate_wave_validators(protocol, mode_id: str, wave_id, specs: list, mock: bool = False) -> dict:
    """Evaluate wave-scoped pre-execute validators before task dispatch."""
    from snodo.core.interfaces import Task
    from snodo.engine.policy import PolicyAction, PolicyEvaluator
    from snodo.engine.validators import ValidatorRunner
    from snodo.infrastructure.config import load_llm_config
    from snodo.validators.runner import resolve_validator_completion

    mode = protocol.get_mode(mode_id)
    if mode is None:
        return {}
    validators = [
        protocol.get_validator(vid)
        for vid in mode.validators
    ]
    validators = [
        v for v in validators
        if v is not None and v.scope == "wave" and v.evaluation_phase == "pre_execute"
    ]
    if not validators:
        return {}

    if mock:
        # --mock runs every task validator against the mock completion; the
        # wave-scoped judge must not be the one call that reaches a real model.
        from snodo.coders.mock import mock_completion_fn
        from snodo.infrastructure.config import load_llm_config as _load_llm_config
        completion_fn, model, validator_config = mock_completion_fn, "mock", _load_llm_config().validator
    else:
        completion_fn, model, validator_config = resolve_validator_completion()
    runner = ValidatorRunner(
        protocol=protocol,
        completion_fn=completion_fn,
        default_model=model,
        validator_config=validator_config or load_llm_config().validator,
        audit_log=None,
        workspace_mcp=None,
        git_mcp=None,
        session_manager=None,
    )
    wave_task = Task(
        id=f"wave:{wave_id}",
        spec="\n\n".join(f"Task {i + 1}: {spec}" for i, spec in enumerate(specs)),
        wave_id=str(wave_id),
    )
    results = runner.run(
        wave_task,
        validators,
        None,
        current_mode=mode_id,
        phase="pre_execute",
        progress_cb=lambda message: print(message, file=sys.stderr, flush=True),
    )
    decision = PolicyEvaluator().evaluate(
        results,
        protocol.disagreement_policy,
        "pre_execute",
        task_ref=wave_task.id,
    )
    if decision.action == PolicyAction.HALT:
        blockers = [
            result for result in results
            if result.severity == "blocker" or getattr(result, "error", False)
        ]
        details = "\n".join(
            f"  {result.validator_id}: {result.justification[:300]}"
            for result in blockers
        )
        reason = f"{decision.justification}"
        if details:
            reason = f"{reason}\n{details}"
        raise RuntimeError(
            f"Wave {wave_id} blocked by wave-scoped validators: {reason}"
        )
    return {result.validator_id: result.model_dump() for result in results}


def _task_completed(tasks_status: dict, task_id: str) -> bool:
    """Check if a task is completed, handling both string and dict entries."""
    entry = tasks_status.get(task_id)
    if isinstance(entry, dict):
        return entry.get("status") == "completed"
    return entry == "completed"


def _task_is_blocked(tasks_status: dict, task_id: str) -> bool:
    """Check if a task is marked blocked, handling both string and dict entries."""
    entry = tasks_status.get(task_id)
    if isinstance(entry, dict):
        return entry.get("status") == "blocked"
    return entry == "blocked"


_HALT_OUTCOME_LABELS = {
    "escalate": "escalated",
    "blocker": "blocked",
    "validator_error": "validator_error",
    "internal_error": "internal_error",
    # The fifth canonical outcome (ADR 015): an environment fault is a
    # non-verdict operational halt, not a statement about the task.
    "environment_error": "environment_error",
}


def _halt_outcome_from_task_state(session, task_id: str, job_id: Optional[str] = None) -> Optional[str]:
    """Return the engine's canonical halt outcome for *task_id* from job state.

    Reads the job state.json records (the engine's own writes, produced by
    ``WritebackMixin._auto_write_halt_payload``) for the task. The job that
    just ran the task (*job_id*, when known to the runner) is checked first;
    otherwise jobs are inspected newest first, stopping at the first matching
    halt so old job history is not parsed. The outcome is the canonical
    ``final_decision`` / ``halt_type`` — one of the five-outcome vocabulary
    (escalate, blocker, validator_error, internal_error, environment_error;
    ADR 015). Returns None when no matching job halt was recorded.
    """
    jobs_dir = Path(str(getattr(session, "project_root", "") or "")) / ".snodo" / "jobs"
    if not jobs_dir.is_dir():
        return None
    entries = sorted((p for p in jobs_dir.iterdir() if p.name != str(job_id) and (p / "state.json").is_file()), key=lambda p: ((p / "state.json").stat().st_mtime_ns, p.name), reverse=True)
    entries = ([jobs_dir / str(job_id)] if job_id else []) + entries
    for job_path in entries:
        if not (state_path := job_path / "state.json").is_file():
            continue
        try:
            data = json.loads(state_path.read_text())
        except (OSError, ValueError, TypeError):
            continue
        halt = data.get("halt") if isinstance(data, dict) else None
        if not isinstance(halt, dict) or halt.get("task_id") != task_id:
            continue
        decision = halt.get("final_decision") or halt.get("halt_type")
        if decision in _HALT_OUTCOME_LABELS:
            return decision
    return None


def _halt_outcome_from_session(session, task_id: str) -> Optional[str]:
    """Return the engine's canonical halt outcome for *task_id* from the session.

    Falls back to the session checkpoint's ``decisions["halt"]`` record when no
    job record exists. Returns None when no halt was recorded.
    """
    if session is None:
        return None
    try:
        halt = session.checkpoint.decisions.get("halt", {})
    except Exception:
        return None
    if not isinstance(halt, dict):
        return None
    record = halt.get(task_id)
    if not isinstance(record, dict):
        return None
    decision = record.get("final_decision") or record.get("halt_type")
    if decision in _HALT_OUTCOME_LABELS:
        return decision
    return None


def _halt_outcome(session, task_id: str, job_id: Optional[str] = None) -> Optional[str]:
    """Return the engine's canonical halt outcome for *task_id*.

    Prefers the persisted job state, then the session checkpoint. None when no
    halt was recorded — an outcome that is not one of the five (e.g. the halt
    record is entirely absent) keeps today's generic classification.
    """
    outcome = _halt_outcome_from_task_state(session, task_id, job_id=job_id)
    if outcome is None:
        outcome = _halt_outcome_from_session(session, task_id)
    return outcome


def _task_record_status(planner, plan: str, task_id: str, exit_code: int, session, job_id: Optional[str] = None) -> str:
    """Record the plan status for a finished task, honoring the engine outcome.

    The status the plan layer records must not lose the operator-facing
    distinction the engine already computed: a task that FAILED judgement is
    ``blocked`` (next attempt retries with the failure context), while a task
    that was never judged, or whose judged work could not be merged, is
    ``errored`` — a different state that must not hand its halt reason to a
    faultless coder as a critique (issue #231). An ``environment_error`` is
    that same non-verdict shape one level deeper: the program was not
    installed where the run executed, so the task is recorded ``errored``,
    not ``blocked`` — no plan retry may re-dispatch a specification that was
    never at fault.

    Returns the status actually recorded.
    """
    outcome = _halt_outcome(session, task_id, job_id=job_id)
    if outcome in ("validator_error", "internal_error", "environment_error"):
        planner.update_status(plan, task_id, "errored")
        return "errored"
    if outcome in ("escalate", "blocker"):
        planner.update_status(plan, task_id, "blocked")
        return "blocked"
    planner.update_status(plan, task_id, "blocked")
    return "blocked"


def _task_outcome_line(task_id: str, outcome: Optional[str]) -> str:
    """Render the named outcome for *task_id*, in operator-actionable terms.

    Backs onto the engine's five-outcome vocabulary (ADR 015) so the label can
    never disagree with what the engine classified: ``blocked`` (failed
    judgement — re-run after addressing the concerns), ``escalated`` (needs a
    human decision — authorize), ``validator_error`` / ``internal_error`` /
    ``environment_error`` (operational faults — re-run, do not retry the task),
    and a missing-halt fallback that says the run failed without a recorded
    outcome.
    """
    if outcome is None:
        return f"[{task_id}] FAILED in"
    labels = {
        "escalate": f"[{task_id}] ESCALATED in",
        "blocker": f"[{task_id}] BLOCKED in",
        "validator_error": f"[{task_id}] VALIDATOR ERROR in",
        "internal_error": f"[{task_id}] INTERNAL ERROR in",
        "environment_error": f"[{task_id}] ENVIRONMENT ERROR in",
    }
    return labels[outcome]

def _task_is_unmerged(tasks_status: dict, task_id: str) -> bool:
    """Check if a task is marked unmerged, handling both string and dict entries."""
    entry = tasks_status.get(task_id)
    if isinstance(entry, dict):
        return entry.get("status") == "unmerged"
    return entry == "unmerged"


def _correct_stale_unmerged(planner, args, task_id: str, spec: str) -> bool:
    """Reconcile a stale ``unmerged`` record against the repository.

    ``unmerged`` is a claim about the tree, and the tree can move underneath
    it: an operator who merges the branch by hand leaves the plan still saying
    ``unmerged``, and a rerun would dispatch a coder against work that is
    already there. Before executing, ask the repository whether the task's
    branch is contained in the base branch — never the plan record, which is
    the thing that can be stale. When it is, the task is done: record
    ``completed``, say the status was corrected and why, and return True so
    the caller moves on. When the branch is genuinely unmerged, or absent,
    return False and let the caller keep today's behaviour.
    """
    from snodo.infrastructure.worktree import task_branch_is_merged
    from snodo.tools.git import resolve_base_branch

    project_root = str(planner.project_root)
    if task_branch_is_merged(project_root, task_id, spec, args.plan) is not True:
        return False

    from snodo.infrastructure.worktree import _task_identity
    _, branch = _task_identity(project_root, task_id, spec, args.plan)
    base = resolve_base_branch(project_root)
    reason = f"branch {branch} is already on {base}"

    planner.update_status(
        args.plan,
        task_id,
        "completed",
        corrected_from="unmerged",
        corrected_reason=reason,
    )
    from snodo.cli.commands.task_record import _record_task_completion
    _record_task_completion(project_root, task_id, "completed")

    audit_log = getattr(args, "audit_log", None)
    if audit_log is None:
        from snodo.infrastructure.audit import AuditLog
        audit_log_path = planner.project_root / ".snodo" / "audit.log"
        if audit_log_path.exists():
            audit_log = AuditLog(str(audit_log_path))
    if audit_log is not None:
        try:
            audit_log.append_event("task_status_corrected", {
                "op": "task_status_corrected",
                "task_ref": task_id,
                "plan": args.plan,
                "from": "unmerged",
                "to": "completed",
                "branch": branch,
                "base": base,
                "reason": reason,
            })
        except Exception as e:  # noqa: BLE001 — the correction stands without the audit tail
            _logger.debug("Could not audit stale-unmerged correction: %s", e)

    print(f"  [{task_id}] stale 'unmerged' corrected to 'completed': {reason}")
    return True


def _resolve_failure_context(session, task_id: str) -> Optional[dict]:
    """Resolve retry failure context for *task_id*, mirroring ``_retry_task``.

    Prefers ``decisions["task_failure"][task_id]`` and falls back to the
    persisted halt record via ``_failure_from_halt_record`` — the same
    resolution ``_retry_task`` uses, reused rather than reimplemented. Returns
    None when neither source yields a dict.
    """
    from snodo.cli.commands.run_cmd import _failure_from_halt_record

    task_failure = session.checkpoint.decisions.get("task_failure", {})
    if not isinstance(task_failure, dict):
        task_failure = {}
    failure = task_failure.get(task_id)
    if not isinstance(failure, dict):
        failure = _failure_from_halt_record(session, task_id)
    return failure


def _plan_retry_decision(planner, args, protocol, task_id: str) -> str:
    """Decide how a blocked task resumes: ``retry``, ``exhausted``, or ``fresh``.

    Mirrors ``_retry_task``'s context resolution and ``max_retries`` handling:
    - ``retry``: failure context exists and retries remain — execute as a retry.
    - ``exhausted``: failure context exists but ``max_retries`` is reached — do
      not re-execute; prints the abandon/override guidance.
    - ``fresh``: no failure context (or no session manager) — run the task
      fresh, today's behaviour.
    """
    session_manager = getattr(args, "session_manager", None)
    if session_manager is None:
        return "fresh"

    from snodo.infrastructure.state import read_state
    project_root = str(planner.project_root)
    state = read_state(project_root)
    mode = state.current_mode or protocol.initial_mode

    session = session_manager.get_active_session(mode, project_root)
    if session is None:
        return "fresh"

    failure = _resolve_failure_context(session, task_id)
    if failure is None:
        return "fresh"

    plan = getattr(args, "plan", None)
    if plan:
        from snodo.cli.commands.plan_retry import replaced_failure_spec
        if replaced_failure_spec(planner, plan, task_id, failure):
            return "retry"

    attempt = failure.get("attempt", 0)
    max_retries = getattr(protocol.execution, "max_retries", 3)
    if attempt >= max_retries:
        print(f"Task {task_id} has failed {max_retries} times.")
        print(f"  Review branch {failure.get('branch', 'unknown')} and either:")
        for option in followup.task_retry_options(task_id):
            print(f"  - {option}")
        return "exhausted"
    return "retry"


def _unmet_dependency_label(all_waves: list, tasks_status: dict, dep_id) -> str:
    """Describe why dependency wave *dep_id* is unmet, in operator-actionable terms.

    A wave reaches ``completed`` only once every task in it is both
    gate-verified and merged (``_task_completed``). That single gate collapses
    two different situations into the same "blocked" message: a wave whose
    tasks have not finished (still pending, in progress, blocked, or errored)
    needs the operator to look at the tasks, while a wave whose tasks have all
    finished and are sitting ``unmerged`` needs the operator to look at the
    merge, not rerun anything. The distinction is already in the task
    records — no new status, wave state, or halt type is introduced.

    Returns the dependency id alone when the wave has not finished (today's
    wording, unchanged), or the id plus the unmerged task ids when every task
    in the wave has finished but none have landed.
    """
    wave = next(
        (w for w in all_waves if str(w.get("id")) == str(dep_id)), None
    )
    wave_tasks = wave.get("tasks", []) if wave else []
    unmerged = [t for t in wave_tasks if _task_is_unmerged(tasks_status, t)]
    not_finished = [
        t for t in wave_tasks
        if not _task_completed(tasks_status, t) and not _task_is_unmerged(tasks_status, t)
    ]
    if not_finished or not unmerged:
        return str(dep_id)
    return f"{dep_id} (finished, waiting to merge: {', '.join(unmerged)})"


def _get_completed_waves(waves: list, tasks_status: dict) -> set:
    """Determine which waves are fully completed.

    Args:
        waves: All waves from plan data
        tasks_status: Task status mapping

    Returns:
        Set of completed wave IDs (stored as both str and raw values)
    """
    completed = set()
    for wave in waves:
        wid = wave.get("id")
        wave_tasks = wave.get("tasks", [])
        if wave_tasks and all(_task_completed(tasks_status, str(t)) or _task_completed(tasks_status, t) for t in wave_tasks):
            completed.add(wid)
            completed.add(str(wid))
    return completed


def _session_for_task(args, planner, protocol, task_id: str):
    """Resolve the active session whose checkpoint holds *task_id*'s halt record.

    Mirrors ``_plan_retry_decision``'s session resolution so the outcome read
    and the retry decision read the same session, and so a failed-task lookup
    with no session manager (e.g. inline tests) degrades to no record — the
    generic classification.

    Returns:
        The active session, or None.
    """
    session_manager = getattr(args, "session_manager", None)
    if session_manager is None:
        return None
    from snodo.infrastructure.state import read_state
    project_root = str(planner.project_root)
    state = read_state(project_root)
    mode = state.current_mode or protocol.initial_mode
    return session_manager.get_active_session(mode, project_root)


def _sequential_task_model(planner, spec, model, model_source):
    """Select a task-specific coder model unless the run has a pin."""
    if model_source != "default":
        return model, model_source
    from snodo.infrastructure.config import load_llm_config
    return select_coder_model_with_source(planner.project_root, spec, load_llm_config().coder, model)


def _execute_wave_task(planner, args, protocol, model, wave_id, task_id, model_source="default") -> bool:
    """Execute a single task within a wave.

    A task the status file already marks "blocked" resumes through the retry
    path when failure context exists (reusing ``_retry_task``'s resolution):
    it is executed as a retry rather than a fresh dispatch, so the failure
    context ``_auto_write_failure_context`` persists is consumed. A task at
    ``max_retries`` is not re-executed. With no failure context, the task runs
    fresh (today's behaviour) and the line says so.

    A failed task is recorded by the outcome the engine decided — the persisted
    halt payload's ``final_decision`` — not by the exit code alone: a task that
    FAILED judgement is recorded ``blocked`` (and retries with failure context),
    while an operational fault (``validator_error`` / ``internal_error``, which
    means the work was never judged) is recorded ``errored`` and must not hand
    the halt reason to a faultless coder on the next attempt (issue #231).

    Returns:
        True on success, False on failure.
    """
    from snodo.cli.commands.run_cmd import _execute_task

    wave_dir = planner.plans_dir / args.plan / f"wave_{wave_id}"
    spec_file = wave_dir / f"{task_id}_task.md"
    if not spec_file.exists():
        planner.update_status(args.plan, task_id, "blocked")
        print(f"  [{task_id}] ERROR: spec file not found", file=sys.stderr)
        return False

    spec = spec_file.read_text()

    task_model, task_model_source = _sequential_task_model(planner, spec, model, model_source)

    status_data = planner.get_status(args.plan)
    tasks_status = status_data.get("tasks", {})
    if _task_is_unmerged(tasks_status, task_id):
        if _correct_stale_unmerged(planner, args, task_id, spec):
            return True
        print(f"  [{task_id}] unmerged branch found; attempting fast-path merge")
        start_mono, start_wall = time.monotonic(), time.time()
        audit_log = getattr(args, "audit_log", None)
        if audit_log is None:
            from snodo.infrastructure.audit import AuditLog
            audit_log_path = planner.project_root / ".snodo" / "audit.log"
            if audit_log_path.exists():
                audit_log = AuditLog(str(audit_log_path))
        session_manager = getattr(args, "session_manager", None)
        from snodo.infrastructure.state import read_state
        state = read_state(str(planner.project_root))
        mode = getattr(args, "mode", None) or state.current_mode or protocol.initial_mode
        session = session_manager.get_active_session(mode, str(planner.project_root)) if session_manager else None
        session_id = session.session_id if session else None

        from snodo.cli.commands.run_cmd import _try_merge_unmerged_task
        merge_success = _try_merge_unmerged_task(
            str(planner.project_root),
            task_id,
            spec,
            protocol=protocol,
            session_id=session_id,
            audit_log=audit_log,
            plan_name=args.plan, mode=mode,
        )
        end_mono, end_wall = time.monotonic(), time.time()
        dur_str = _format_duration(end_mono - start_mono)
        start_str = _format_timestamp(start_wall)
        end_str = _format_timestamp(end_wall)

        if merge_success is True:
            planner.update_status(args.plan, task_id, "completed")
            print(f"  [{task_id}] completed in {dur_str} (started {start_str}, finished {end_str})")
            return True
        elif merge_success is False:
            planner.update_status(args.plan, task_id, "unmerged")
            print(
                f"  [{task_id}] complete (unmerged) in {dur_str} (started {start_str}, finished {end_str})",
                file=sys.stderr,
            )
            return False
        print(f"  [{task_id}] unmerged branch not found or unverified; running fresh")

    if _task_is_blocked(tasks_status, task_id):
        decision = _plan_retry_decision(planner, args, protocol, task_id)
        if decision == "exhausted":
            print(f"  [{task_id}] not re-executed (max_retries reached)")
            return False
        if decision == "retry":
            from snodo.cli.commands.run_cmd import _retry_task
            import dataclasses
            retry_args = (
                dataclasses.replace(args, plan_wave=str(wave_id))
                if dataclasses.is_dataclass(args)
                else args
            )
            if not dataclasses.is_dataclass(retry_args):
                retry_args.plan_wave = str(wave_id)
            project_root = str(planner.project_root)
            session_manager = getattr(args, "session_manager", None)
            print(
                f"  [{task_id}] resuming as retry (failure context found)\n"
                f"{format_coder_model_log_line(task_model, task_model_source)}", flush=True,
            )
            start_mono, start_wall = time.monotonic(), time.time()
            from snodo.cli.commands.plan_retry import retry_args_with_replaced_spec
            failure = _resolve_failure_context(_session_for_task(args, planner, protocol, task_id), task_id)
            retry_args = retry_args_with_replaced_spec(retry_args, planner, args.plan, task_id, failure)
            if task_model_source == "jev":
                retry_args = dataclasses.replace(retry_args, model=task_model) if dataclasses.is_dataclass(retry_args) else (setattr(retry_args, "model", task_model) or retry_args)
            result = _retry_task(retry_args, task_id, project_root, session_manager)
            end_mono, end_wall = time.monotonic(), time.time()
            dur_str = _format_duration(end_mono - start_mono)
            start_str = _format_timestamp(start_wall)
            end_str = _format_timestamp(end_wall)
            if result == 0:
                planner.update_status(args.plan, task_id, "completed")
                print(f"  [{task_id}] completed in {dur_str} (started {start_str}, finished {end_str})")
                return True
            session = _session_for_task(args, planner, protocol, task_id)
            _task_record_status(planner, args.plan, task_id, result, session)
            print(
                f"{_task_outcome_line(task_id, _halt_outcome(session, task_id))} "
                f"{dur_str} (started {start_str}, finished {end_str})",
                file=sys.stderr,
            )
            return False
        # decision == "fresh": no failure context — fall through to fresh run
        print(f"  [{task_id}] no failure context found; running fresh")

    planner.update_status(args.plan, task_id, "in_progress")

    status_entry = planner.get_status(args.plan).get("tasks", {}).get(task_id, {})
    module_id = status_entry.get("module_id") if isinstance(status_entry, dict) else None
    task = Task(id=task_id, spec=spec, module_id=module_id, plan_name=args.plan, plan_wave=str(wave_id))
    print(
        f"  [{task_id}] executing...\n{format_coder_model_log_line(task_model, task_model_source)}",
        flush=True,
    )
    start_mono = time.monotonic()
    start_wall = time.time()
    from snodo.cli.commands.plan_retry import fresh_start_args_for_plan_task
    args = fresh_start_args_for_plan_task(args, planner, protocol, task_id)
    result = _execute_task(args, protocol, task, task_model)
    end_mono = time.monotonic()
    end_wall = time.time()
    dur_str = _format_duration(end_mono - start_mono)
    start_str = _format_timestamp(start_wall)
    end_str = _format_timestamp(end_wall)

    if result == 0:
        planner.update_status(args.plan, task_id, "completed")
        print(f"  [{task_id}] completed in {dur_str} (started {start_str}, finished {end_str})")
        return True
    elif result == 2:
        planner.update_status(args.plan, task_id, "unmerged")
        print(
            f"  [{task_id}] complete (unmerged) in {dur_str} (started {start_str}, finished {end_str})",
            file=sys.stderr,
        )
        return False
    else:
        session = _session_for_task(args, planner, protocol, task_id)
        _task_record_status(planner, args.plan, task_id, result, session)
        print(
            f"{_task_outcome_line(task_id, _halt_outcome(session, task_id))} "
            f"{dur_str} (started {start_str}, finished {end_str})",
            file=sys.stderr,
        )
        return False


def _should_skip_task(task_id, tasks_status, interactive) -> bool:
    """Check if a task should be skipped (completed or user declined).

    Returns:
        True if the task should be skipped.
    """
    if _task_completed(tasks_status, task_id):
        print(f"  [{task_id}] skipped (completed)")
        return True
    if interactive:
        answer = input(f"  Execute {task_id}? [y/N] ").strip().lower()
        if answer != "y":
            print(f"  [{task_id}] skipped (user)")
            return True
    return False


def _execute_wave_tasks_concurrent(
    planner, args, protocol, model, wave_id, tasks_to_run: list, effective_concurrency: int, model_source="default"
) -> bool:
    """Execute wave tasks concurrently via JobManager background job dispatch.

    Dispatches tasks as isolated background processes (up to effective_concurrency
    at a time) under .snodo/jobs/<job_id>, waits for all tasks to complete,
    updates planner status, and ensures sibling tasks run to completion even if
    one fails.

    Returns:
        True if all tasks succeeded, False if any task failed or blocked.
    """
    from snodo.jobs import JobManager, JobError, TERMINAL_STATUSES
    from snodo.coders import resolve_coder_name
    from snodo.infrastructure.state import read_state

    project_root = str(planner.project_root)
    manager = JobManager(project_root)

    state = read_state(project_root)
    mode = getattr(args, "mode", None) or state.current_mode or protocol.initial_mode
    mode_obj = protocol.get_mode(mode)
    mode_coder = getattr(mode_obj, "coder", None) if mode_obj else None

    wave_failed = False
    active_jobs: dict[str, str] = {}  # job_id -> task_id
    task_start_mono: dict[str, float] = {}
    task_start_wall: dict[str, float] = {}
    pending_tasks = list(tasks_to_run)

    def _poll_active():
        nonlocal wave_failed
        for j_id, t_id in list(active_jobs.items()):
            try:
                st = manager.get_status(j_id)
                status = st.get("status")
                if status in TERMINAL_STATUSES:
                    exit_code = st.get("exit_code")
                    session = _session_for_task(args, planner, protocol, t_id)
                    outcome = _halt_outcome(session, t_id, job_id=j_id)
                    now_mono, now_wall = time.monotonic(), time.time()
                    job_started = st.get("started_at")
                    job_completed = st.get("completed_at")
                    t_start_wall = job_started or task_start_wall.get(t_id, now_wall)
                    t_end_wall = job_completed or now_wall

                    if job_started is not None and job_completed is not None:
                        task_duration = max(0.0, float(job_completed) - float(job_started))
                    else:
                        t_start_mono = task_start_mono.get(t_id, now_mono)
                        task_duration = max(0.0, now_mono - t_start_mono)

                    dur_str = _format_duration(task_duration)
                    start_str = _format_timestamp(t_start_wall)
                    end_str = _format_timestamp(t_end_wall)

                    if status == "completed" and exit_code == 0:
                        planner.update_status(args.plan, t_id, "completed")
                        print(f"  [{t_id}] completed (job {j_id}) in {dur_str} (started {start_str}, finished {end_str})")
                    elif status == "unmerged" or exit_code == 2:
                        planner.update_status(args.plan, t_id, "unmerged")
                        print(
                            f"  [{t_id}] complete (unmerged) (job {j_id}) in {dur_str} (started {start_str}, finished {end_str})",
                            file=sys.stderr,
                        )
                        wave_failed = True
                    else:
                        _task_record_status(planner, args.plan, t_id, exit_code or 1, session, job_id=j_id)
                        err_msg = st.get("error") or "execution failed"
                        print(
                            f"{_task_outcome_line(t_id, outcome)} {dur_str} "
                            f"(started {start_str}, finished {end_str}): {err_msg}",
                            file=sys.stderr,
                        )
                        wave_failed = True
                    active_jobs.pop(j_id, None)
            except Exception as e:
                now_mono = time.monotonic()
                now_wall = time.time()
                t_start_mono = task_start_mono.get(t_id, now_mono)
                t_start_wall = task_start_wall.get(t_id, now_wall)
                task_duration = max(0.0, now_mono - t_start_mono)
                dur_str = _format_duration(task_duration)
                start_str = _format_timestamp(t_start_wall)
                end_str = _format_timestamp(now_wall)

                planner.update_status(args.plan, t_id, "errored")
                print(
                    f"  [{t_id}] ERROR checking job {j_id} in {dur_str} (started {start_str}, finished {end_str}): {e}",
                    file=sys.stderr,
                )
                wave_failed = True
                active_jobs.pop(j_id, None)

    for task_id in pending_tasks:
        wave_dir = planner.plans_dir / args.plan / f"wave_{wave_id}"
        spec_file = wave_dir / f"{task_id}_task.md"
        if not spec_file.exists():
            planner.update_status(args.plan, task_id, "blocked")
            print(f"  [{task_id}] ERROR: spec file not found", file=sys.stderr)
            wave_failed = True
            continue

        spec = spec_file.read_text()
        task_model, task_model_source = _sequential_task_model(
            planner, spec, model, model_source
        )
        task_coder = resolve_coder_name(
            model=task_model,
            mode_coder=mode_coder,
            cli_coder=getattr(args, "coder", None),
            use_mock=getattr(args, "mock", False),
        )
        tasks_status = planner.get_status(args.plan).get("tasks", {})
        if _task_is_unmerged(tasks_status, task_id):
            if _correct_stale_unmerged(planner, args, task_id, spec):
                continue
            print(f"  [{task_id}] unmerged branch found; attempting fast-path merge")
            start_mono, start_wall = time.monotonic(), time.time()
            audit_log = getattr(args, "audit_log", None)
            if audit_log is None:
                from snodo.infrastructure.audit import AuditLog
                audit_log_path = Path(project_root) / ".snodo" / "audit.log"
                if audit_log_path.exists():
                    audit_log = AuditLog(str(audit_log_path))
            session_manager = getattr(args, "session_manager", None)
            session = session_manager.get_active_session(mode, project_root) if session_manager else None
            session_id = session.session_id if session else None

            from snodo.cli.commands.run_cmd import _try_merge_unmerged_task
            merge_success = _try_merge_unmerged_task(
                project_root,
                task_id,
                spec,
                protocol=protocol,
                session_id=session_id,
                audit_log=audit_log,
                plan_name=args.plan, mode=mode,
            )
            end_mono, end_wall = time.monotonic(), time.time()
            dur_str = _format_duration(end_mono - start_mono)
            start_str = _format_timestamp(start_wall)
            end_str = _format_timestamp(end_wall)

            if merge_success is True:
                planner.update_status(args.plan, task_id, "completed")
                print(f"  [{task_id}] completed in {dur_str} (started {start_str}, finished {end_str})")
                continue
            elif merge_success is False:
                planner.update_status(args.plan, task_id, "unmerged")
                print(
                    f"  [{task_id}] complete (unmerged) in {dur_str} (started {start_str}, finished {end_str})",
                    file=sys.stderr,
                )
                wave_failed = True
                continue
            print(f"  [{task_id}] unmerged branch not found or unverified; running fresh")

        is_retry = False
        from snodo.cli.commands.plan_retry import fresh_start_for_plan_task
        replaced_spec = fresh_start_for_plan_task(args, planner, protocol, task_id)
        if _task_is_blocked(tasks_status, task_id):
            decision = _plan_retry_decision(planner, args, protocol, task_id)
            if decision == "exhausted":
                print(f"  [{task_id}] not re-executed (max_retries reached)")
                wave_failed = True
                continue
            if decision == "retry":
                is_retry = True
                print(f"  [{task_id}] resuming as retry (failure context found)")
            else:
                print(f"  [{task_id}] no failure context found; running fresh")

        planner.update_status(args.plan, task_id, "in_progress")

        task_args = {
            "task_id": task_id,
            "description": spec,
            "protocol": args.protocol,
            "model": task_model,
            "coder": task_coder,
            "mode": mode,
            "mock": getattr(args, "mock", False),
            "verbose": getattr(args, "verbose", False),
            "no_isolation": getattr(args, "no_isolation", False),
            "cwd": project_root,
            "task_plan": args.plan,
            "task_wave": str(wave_id),
            "base": os.environ.get("SNODO_PLAN_INTEGRATION_BRANCH"),
        }
        # Name the plan-run job that spawned this task, when there is one, so
        # list_jobs can tell a plan run from the tasks it spawned (Fixes #254).
        parent_job = os.environ.get("SNODO_JOB_ID")
        if parent_job:
            task_args["parent_job"] = parent_job
        if is_retry:
            task_args["retry"] = task_id
        if replaced_spec:
            task_args["fresh_start"] = True
        if getattr(args, "resume", None):
            task_args["resume"] = args.resume

        try:
            print(format_coder_model_log_line(task_model, task_model_source), flush=True)
            task_start_mono[task_id], task_start_wall[task_id] = time.monotonic(), time.time()
            job_id = manager.submit(task_args)
            active_jobs[job_id] = task_id
            print(f"  [{task_id}] executing (job {job_id})...")
        except (ValueError, JobError) as e:
            planner.update_status(args.plan, task_id, "errored")
            print(f"  [{task_id}] ERROR submitting job: {e}", file=sys.stderr)
            wave_failed = True
            continue

        while len(active_jobs) >= effective_concurrency:
            time.sleep(0.05)
            _poll_active()

    while active_jobs:
        time.sleep(0.05)
        _poll_active()

    return not wave_failed


def _execute_waves(waves, planner, args, protocol, model,
                   all_waves, interactive, effective_concurrency: int = 1, model_source="default",
                   on_wave_complete=None, on_wave_start=None) -> bool:
    """Execute waves in order, respecting dependencies and concurrency limits.

    Returns:
        True if any task failed or wave was blocked, False if all succeeded.
    """
    has_failed_or_blocked = False
    for wave in waves:
        if on_wave_start is not None:
            try:
                on_wave_start()
            except Exception as exc:
                print(f"Error before wave {wave.get('id')}: {exc}", file=sys.stderr)
                return True
        status_data = planner.get_status(args.plan)
        tasks_status = status_data.get("tasks", {})
        completed_waves = _get_completed_waves(all_waves, tasks_status)

        wave_id = wave.get("id")
        deps = wave.get("depends_on", [])

        unmet = [d for d in deps if d not in completed_waves and str(d) not in completed_waves]
        if unmet:
            labels = [_unmet_dependency_label(all_waves, tasks_status, d) for d in unmet]
            print(f"Wave {wave_id}: blocked (depends on: {', '.join(labels)})")
            has_failed_or_blocked = True
            continue

        print(f"Wave {wave_id}:")
        tasks_to_run = []
        for task_id in wave.get("tasks", []):
            if _should_skip_task(task_id, tasks_status, interactive):
                continue
            tasks_to_run.append(task_id)

        if not tasks_to_run:
            # A completed wave can still have undelivered integration work (for
            # example, its final task status was recorded manually). Re-running
            # it must cross the same delivery boundary as a freshly completed wave.
            wave_status = planner.get_status(args.plan).get("tasks", {})
            wave_complete = bool(wave.get("tasks")) and all(
                _task_completed(wave_status, task_id) for task_id in wave.get("tasks", [])
            )
            if wave_complete and on_wave_complete is not None and on_wave_complete():
                has_failed_or_blocked = True
            continue

        wave_specs = []
        wave_dir = planner.plans_dir / args.plan / f"wave_{wave_id}"
        try:
            for task_id in tasks_to_run:
                wave_specs.append(
                    (wave_dir / f"{task_id}_task.md").read_text()
                )
            wave_verdicts = _evaluate_wave_validators(
                protocol, getattr(args, "mode", None) or protocol.initial_mode,
                wave_id, wave_specs, mock=bool(getattr(args, "mock", False)),
            )
        except Exception as e:
            for task_id in tasks_to_run:
                planner.update_status(args.plan, task_id, "blocked")
            print(f"Wave {wave_id}: blocked by wave-scoped validation: {e}", file=sys.stderr)
            has_failed_or_blocked = True
            continue

        previous_wave_verdicts = os.environ.get("SNODO_WAVE_VERDICTS")
        if wave_verdicts:
            os.environ["SNODO_WAVE_VERDICTS"] = json.dumps(wave_verdicts)

        wave_start_mono = time.monotonic()
        wave_failed = False
        try:
            if effective_concurrency <= 1 or len(tasks_to_run) <= 1:
                for task_id in tasks_to_run:
                    if not _execute_wave_task(planner, args, protocol, model, wave_id, task_id, model_source=model_source):
                        wave_failed = True
                        has_failed_or_blocked = True
            else:
                success = _execute_wave_tasks_concurrent(
                    planner, args, protocol, model, wave_id, tasks_to_run, effective_concurrency, model_source=model_source
                )
                if not success:
                    wave_failed = True
                    has_failed_or_blocked = True
        finally:
            if previous_wave_verdicts is None:
                os.environ.pop("SNODO_WAVE_VERDICTS", None)
            else:
                os.environ["SNODO_WAVE_VERDICTS"] = previous_wave_verdicts

        wave_end_mono = time.monotonic()
        wave_dur = wave_end_mono - wave_start_mono
        print(f"Wave {wave_id} total: {_format_duration(wave_dur)}")
        # Only deliver when every task belonging to this wave is complete.
        # In particular, a successful sibling must not leak out of a blocked
        # wave. Queue runs retain their queue-level delivery boundary.
        if not wave_failed and on_wave_complete is not None:
            wave_status = planner.get_status(args.plan).get("tasks", {})
            wave_complete = all(
                (entry.get("status") if isinstance(entry, dict) else entry) == "completed"
                for task_id in wave.get("tasks", [])
                for entry in [wave_status.get(task_id)]
            )
            if wave_complete and on_wave_complete():
                has_failed_or_blocked = True

    return has_failed_or_blocked


def _print_plan_progress(planner, plan_name: str) -> None:
    """Print final plan progress."""
    status_data = planner.get_status(plan_name)
    tasks = status_data.get("tasks", {})
    done = sum(1 for s in tasks.values()
               if (s.get("status") if isinstance(s, dict) else s) == "completed")
    print(f"\nPlan progress: {done}/{len(tasks)} completed")


def _run_plan(args, fixture_identity: Optional[str] = None) -> int:
    """Execute a plan's tasks through the protocol loop."""
    from snodo.mcp.planner import PlannerMCP, PlannerError

    protocol_path = Path(args.protocol)
    protocol = load_protocol(protocol_path)
    if not protocol:
        return 1

    state = read_state(str(Path.cwd()))
    active_mode = getattr(args, "mode", None) or state.current_mode or protocol.initial_mode
    model, model_source = resolve_coder_model_with_source(args.model, protocol, ConfigManager(), mode=active_mode)

    with provider_env(model):
        try:
            from snodo.infrastructure.paths import require_project_root
            from snodo.mcp.planner import plan_history_shape
            project_root = require_project_root()
            audit_log = getattr(args, "audit_log", None)
            session_manager = getattr(args, "session_manager", None)
            if audit_log is None or session_manager is None:
                from snodo.infrastructure.audit import get_audit_log
                from snodo.infrastructure.session import SessionManager
                from snodo.project import get_project_id
                project_id, _ = get_project_id(project_root)
                audit_log = audit_log or get_audit_log(project_id=project_id)
                session_manager = session_manager or SessionManager(audit_log=audit_log)

                # `snodo run --plan` already wires these before reaching here;
                # direct `snodo plan run` must initialize the same context.
                import dataclasses
                if dataclasses.is_dataclass(args):
                    args = dataclasses.replace(
                        args, audit_log=audit_log, session_manager=session_manager,
                    )
                else:
                    args.audit_log = audit_log
                    args.session_manager = session_manager

            planner = PlannerMCP(project_root, audit_log=audit_log)
            plan_data = planner.get_plan(args.plan)
            trigger = getattr(args, "trigger", None) or os.environ.get("SNODO_PLAN_TRIGGER") or "cli"
            status_data = planner.get_status(args.plan)
            from snodo.compiler.models import Plan
            plan_model = Plan.from_dict(plan_data, status_data)
        except (ValueError, PlannerError, Exception) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

        plan_dir = planner.plans_dir / args.plan
        # Persist the integration identity before dispatch so interrupted runs
        # reconnect to exactly the same branch and starting point.
        status_data = planner.get_status(args.plan)
        integration = status_data.get("integration") or {}
        integration_branch = integration.get("branch")
        if not integration_branch:
            from snodo.infrastructure.worktree import _name_component, worktree_dir
            from snodo.tools.git import open_repo, resolve_base_branch
            try:
                base_ref = resolve_base_branch(str(project_root))
                with open_repo(str(project_root)) as repo:
                    base_sha = repo.commit(base_ref).hexsha
                    integration_branch = f"plan/{_name_component(args.plan)}/integration"
                    integration_path = worktree_dir(str(project_root)) / _name_component(args.plan) / "integration"
                    integration_path.parent.mkdir(parents=True, exist_ok=True)
                    if integration_branch not in repo.heads:
                        repo.git.worktree("add", str(integration_path), "-b", integration_branch, base_ref)
                    elif not integration_path.exists():
                        repo.git.worktree("add", str(integration_path), integration_branch)
                from snodo.infrastructure.state import atomic_update_json
                atomic_update_json(plan_dir, "status.json", lambda data: data.update(
                    integration={"branch": integration_branch, "base_sha": base_sha}
                ), strict=True)
            except Exception as e:
                # Validation/mock and explicitly non-isolated runs are used
                # without a Git checkout; they do not dispatch isolated task
                # branches that could land on the producer checkout.
                if getattr(args, "mock", False) or getattr(args, "no_isolation", False):
                    _logger.info("Plan integration worktree unavailable for non-isolated run: %s", e)
                    integration_branch = None
                else:
                    print(
                        f"Error: Cannot establish the integration branch for plan '{args.plan}': {e}. "
                        "Run this command from a writable Git checkout and repair the repository/worktree, then retry.",
                        file=sys.stderr,
                    )
                    return 1
        if not integration_branch and not (
            getattr(args, "mock", False) or getattr(args, "no_isolation", False)
        ):
            print(
                f"Error: Plan '{args.plan}' has no integration branch. Repair its integration state before dispatching tasks.",
                file=sys.stderr,
            )
            return 1
        from snodo.compiler.verifier import verify_plan
        verification = verify_plan(plan_model, plan_dir=plan_dir, workspace_root=planner.project_root)

        if verification.warnings:
            print("Warnings:", file=sys.stderr)
            for w in verification.warnings:
                print(f"  - {w}", file=sys.stderr)

        if not verification.passed:
            print(f"Error: Plan verification failed for '{args.plan}':", file=sys.stderr)
            for err in verification.errors:
                print(f"  - {err}", file=sys.stderr)
            return 1

        if trigger != "mcp":
            audit_log.append_event("plan_proposed", {
                "op": "plan_proposed",
                **plan_history_shape(plan_data, args.plan),
            })
            run_event = {
                "op": "plan_run",
                **plan_history_shape(plan_data, args.plan),
                "trigger": trigger,
                "job_id": os.environ.get("SNODO_JOB_ID") or None,
                "mode": active_mode,
            }
            queue = getattr(args, "queue", None) or os.environ.get("SNODO_PLAN_QUEUE")
            if trigger == "queue" and queue:
                run_event["queue"] = queue
            audit_log.append_event("plan_run", run_event)
        else:
            # MCP-dispatched plan jobs have run history too; proposal is kept
            # separate because the plan was not proposed by this execution.
            audit_log.append_event("plan_run", {
                "op": "plan_run",
                **plan_history_shape(plan_data, args.plan),
                "trigger": trigger,
                "job_id": os.environ.get("SNODO_JOB_ID") or None,
                "mode": active_mode,
            })

        all_waves = plan_data.get("waves", [])
        waves = filter_plan_waves(all_waves, getattr(args, "wave", None))
        if waves is None:
            return 1

        # Queue runs drain already-finished plans without repeating their headers.
        # Direct plan runs retain the historical header even when nothing remains.
        if trigger != "queue" or any(
            not _task_completed(status_data.get("tasks", {}), str(task_id))
            for wave in waves
            for task_id in wave.get("tasks", [])
        ):
            if fixture_identity:
                print(f"Benchmark fixture: {fixture_identity}")
            print(f"Plan: {plan_data.get('name', args.plan)}")
            print(f"Intent: {plan_data.get('intent', 'N/A')}")
            print()

        from snodo.infrastructure.config import load_llm_config
        mode_ceiling = protocol.concurrency_for(active_mode) if hasattr(protocol, "concurrency_for") else 1
        llm_cfg = load_llm_config()
        operator_capacity = getattr(llm_cfg.coder, "concurrency", 1)
        effective_concurrency = max(1, min(int(mode_ceiling), int(operator_capacity)))

        interactive = getattr(args, "interactive", False)
        if interactive and effective_concurrency > 1:
            print(
                f"Error: --interactive is incompatible with concurrent wave execution (concurrency={effective_concurrency}).",
                file=sys.stderr,
            )
            return 1

        previous_integration_branch = os.environ.get("SNODO_PLAN_INTEGRATION_BRANCH")
        if integration_branch:
            os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = integration_branch
        else:
            os.environ.pop("SNODO_PLAN_INTEGRATION_BRANCH", None)
        queue_integration_branch = os.environ.get("SNODO_QUEUE_INTEGRATION_BRANCH")
        deliver_wave = None
        if integration_branch and not queue_integration_branch:
            def deliver_wave():
                return deliver_healthy_plan_wave(
                    str(project_root), integration_branch, args.plan, plan_data,
                    protocol, active_mode, audit_log,
                )
        def sync_integration_before_wave():
            refresh_plan_integration(str(project_root), args.plan, plan_dir, integration_branch)

        plan_start_mono = time.monotonic()
        failed = _execute_waves(
            waves, planner, args, protocol, model,
            all_waves, interactive, effective_concurrency=effective_concurrency,
            model_source=model_source, on_wave_complete=deliver_wave, on_wave_start=sync_integration_before_wave,
        )
        if previous_integration_branch is None:
            os.environ.pop("SNODO_PLAN_INTEGRATION_BRANCH", None)
        else:
            os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = previous_integration_branch

        if not failed and getattr(args, "wave", None) is None and integration_branch:
            statuses = planner.get_status(args.plan).get("tasks", {})
            all_complete = all(
                (entry.get("status") if isinstance(entry, dict) else entry) == "completed"
                for entry in statuses.values()
            )
            if all_complete and queue_integration_branch:
                try:
                    from snodo.infrastructure.worktree import _name_component, worktree_dir
                    from snodo.tools.git import open_repo
                    plan_integration_path = (
                        worktree_dir(str(project_root)) / _name_component(args.plan) / "integration"
                    )
                    queue_path = worktree_dir(str(project_root)) / "queues" / _name_component(getattr(args, "queue", "default")) / "integration"
                    if not _verify_queue_merge_head(
                        str(project_root), plan_integration_path,
                        str(plan_data.get("name", args.plan)), protocol, audit_log,
                        integration_branch,
                    ):
                        failed = True
                        raise RuntimeError("plan integration head has no passing verification")
                    with open_repo(str(queue_path)) as repo:
                        repo.git.merge("--no-edit", integration_branch)
                    queue_task_ref = f"queue:{getattr(args, 'queue', 'default')}"
                    if not _verify_queue_merge_head(
                        str(queue_path), queue_path, queue_task_ref, protocol,
                        audit_log, queue_integration_branch,
                    ):
                        failed = True
                except Exception as exc:
                    print(f"Queue integration merge failed for {args.plan}: {exc}", file=sys.stderr)
                    failed = True
            elif all_complete and deliver_wave is not None:
                if deliver_wave():
                    failed = True


        _print_plan_progress(planner, args.plan)
        job_id = os.environ.get("SNODO_JOB_ID")
        if job_id and getattr(args, "token_stats", False):
            state_path = Path(project_root) / ".snodo" / "jobs" / job_id / "state.json"
            try:
                job_state = json.loads(state_path.read_text())
            except (OSError, ValueError):
                job_state = None
            usage = job_state.get("usage") if isinstance(job_state, dict) else None
            records = [record for record in usage if isinstance(record, dict)] if isinstance(usage, list) else []
            if records:
                from snodo.usage_summary import render_usage_summary, summarize_usage
                elapsed = max(0.0, time.monotonic() - plan_start_mono)
                for line in render_usage_summary(summarize_usage(records, elapsed), elapsed):
                    print(line)
        from snodo.cli.commands.plan_delivery import print_blocked_plan_outcome
        final_status = planner.get_status(args.plan)
        print_blocked_plan_outcome(
            str(project_root), args.plan, plan_data, final_status.get("tasks", {}),
            (final_status.get("integration") or {}).get("branch"),
        )
        return 1 if failed else 0
