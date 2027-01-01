"""Run queued plans in FIFO order (ADR 053)."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import typer
import yaml

from snodo.infrastructure import telemetry
from snodo.infrastructure.cloud_sync import push_pending_events
from snodo.infrastructure.paths import require_project_root

# Attached to the single `snodo queue` group owned by queue_cmd; defining a
# second Typer named "queue" here would replace that group at discovery.
from snodo.cli.commands import queue_cmd as _queue_group

_logger = logging.getLogger(__name__)

QUEUE_RUN_COUNTER = "snodo.queue.runs"
QUEUE_RUN_DURATION = "snodo.queue.duration"
QUEUE_RUN_LOG = "queue.run"

_BASE_PIN_LOCK = Lock()


def _queue_meta_path(project_root: Path, queue_name: str) -> Path:
    return project_root / ".snodo" / "queue-integration" / f"{queue_name}.json"


def _read_queue_record(project_root: Path, queue_name: str) -> dict:
    meta = _queue_meta_path(project_root, queue_name)
    if not meta.exists():
        return {}
    try:
        data = json.loads(meta.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f"Could not read queue integration record {meta}: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _protocol_base_branch(protocol_config) -> str | None:
    execution = getattr(protocol_config, "execution", None)
    return getattr(execution, "base_branch", None)


def _recorded_base_branch(data: dict) -> str | None:
    value = data.get("base_branch") or data.get("base")
    return str(value) if value else None


def _resolve_queue_base(project_root: Path, option: str | None, protocol_config,
                        queue_names: list[str]) -> tuple[str | None, str | None]:
    """Resolve one concrete base for a queue run, or return an error message.

    The launch option wins over the protocol field. A recorded base in a queue
    integration file is reused on resume unless the option names a different
    base, which is refused so a queue cannot change base halfway.
    """
    from snodo.tools.git import GitError, resolve_base_branch_to_pin

    recorded: dict[str, str] = {}
    for name in queue_names:
        try:
            data = _read_queue_record(project_root, name)
        except ValueError as exc:
            return None, str(exc)
        value = _recorded_base_branch(data)
        if value:
            recorded[name] = value
    if len(set(recorded.values())) > 1:
        detail = ", ".join(f"{name}={value}" for name, value in sorted(recorded.items()))
        return None, (
            f"Selected queues were started with different bases ({detail}); "
            "run them separately."
        )
    recorded_base = next(iter(recorded.values()), None)
    if recorded_base is not None:
        if option is not None:
            try:
                requested_base = resolve_base_branch_to_pin(str(project_root), option)
            except GitError as exc:
                return None, str(exc)
            if requested_base != recorded_base:
                return None, (
                    f"Queue base is already recorded as {recorded_base!r}; "
                    f"--base-branch {option!r} resolves to {requested_base!r}, "
                    "and a queue cannot change base on resume"
                )
        return recorded_base, None

    requested = option if option is not None else _protocol_base_branch(protocol_config)
    if not requested:
        requested = None
    try:
        return resolve_base_branch_to_pin(str(project_root), requested), None
    except GitError as exc:
        return None, str(exc)


def _pin_queue_base(base: str) -> tuple[str | None, str | None]:
    """Pin *base* in this process; refuse to replace a different existing pin."""
    from snodo.tools.git import BASE_BRANCH_ENV, pin_base_branch

    with _BASE_PIN_LOCK:
        previous = os.environ.get(BASE_BRANCH_ENV)
        existing = previous or ""
        if existing and existing != base:
            return previous, (
                f"Base {base!r} conflicts with the base already pinned in this "
                f"process ({existing!r}); concurrent queues cannot use different bases."
            )
        pin_base_branch(base)
        return previous, None


def _restore_queue_base(previous: str | None) -> None:
    from snodo.tools.git import BASE_BRANCH_ENV

    with _BASE_PIN_LOCK:
        if previous is None:
            os.environ.pop(BASE_BRANCH_ENV, None)
        else:
            os.environ[BASE_BRANCH_ENV] = previous


def _telemetry_failure(operation: str, exc: BaseException) -> None:
    """Log a swallowed queue telemetry failure without exposing detail."""
    try:
        _logger.debug(
            "queue telemetry %s failed (%s)", operation, type(exc).__name__
        )
    except Exception:
        return


def _record_queue_run(queue_name: str, outcome: str, duration_ms: float | None) -> None:
    """Record one finished queue run; telemetry failures never escape."""
    try:
        if not telemetry.is_enabled():
            return
    except Exception as exc:
        _telemetry_failure("enabled check", exc)
        return

    attributes = {"outcome": outcome}
    try:
        telemetry.record_counter(QUEUE_RUN_COUNTER, 1, attributes)
    except Exception as exc:
        _telemetry_failure("record counter", exc)
    try:
        telemetry.record_duration(QUEUE_RUN_DURATION, duration_ms, attributes)
    except Exception as exc:
        _telemetry_failure("record duration", exc)
    fields = {"queue": queue_name, "outcome": outcome}
    if duration_ms is not None:
        fields["duration_ms"] = duration_ms
    try:
        telemetry.record_log(QUEUE_RUN_LOG, fields)
    except Exception as exc:
        _telemetry_failure("record log", exc)


@_queue_group.app.command("run")
def queue_run(
    queues: str | None = typer.Argument(
        None, help="Queue name or comma-separated queue names (defaults to 'default')",
    ),
    all_queues: bool = typer.Option(False, "--all", help="Run every queue in creation order"),
    non_blocking: bool | None = typer.Option(
        None, "--non-blocking/--blocking", help="Continue past unfinished plans",
    ),
    parallel_run: int | None = typer.Option(
        None, "--parallel-run", min=1, help="Maximum concurrent plans per queue",
    ),
    protocol: str = typer.Option(".snodo/protocol.yml", "--protocol", help="Protocol file"),
    base_branch: str | None = typer.Option(
        None, "--base-branch",
        help="Base branch name, 'current', or commit sha for every plan in the queue",
    ),
    mock: bool = typer.Option(False, "--mock", help="Use mock coder"),
    token_stats: bool = typer.Option(False, "--token-stats", help="Print token usage tables"),
):
    """Run queued plans until each queue is empty or blocked."""
    return _queue_run(
        queues, all_queues, non_blocking, parallel_run, protocol, mock,
        base_branch, token_stats,
    )


def _queue_run(
    queues: str | None = None,
    all_queues: bool = False,
    non_blocking: bool | None = None,
    parallel_run: int | None = None,
    protocol: str = ".snodo/protocol.yml",
    mock: bool = False,
    base_branch: str | None = None,
    token_stats: bool = False,
) -> int:
    from snodo.cli.commands import load_protocol
    from snodo.cli.commands.plan_run import _run_plan
    from snodo.cli.commands.run_cmd import RunArgs
    from snodo.infrastructure.queue_store import QueueError, QueueStore

    project_root = Path(require_project_root())
    try:
        from snodo.infrastructure.signing_keys import ensure_keypair
        if ensure_keypair():
            print("New signing keys were created for this machine.", file=sys.stderr)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    protocol_obj = load_protocol(Path(protocol))
    if not protocol_obj:
        return 1
    queue_config = protocol_obj.queue
    skip_blocked = queue_config.non_blocking if non_blocking is None else non_blocking
    concurrency = parallel_run if parallel_run is not None else queue_config.parallel_runs
    if concurrency > 1 and not skip_blocked:
        print("Note: --parallel-run requires --non-blocking; running one plan at a time.")
        concurrency = 1

    store = QueueStore(project_root)
    try:
        queue_map = store.list_queues()
        if all_queues:
            if queues:
                raise QueueError("Specify queue names or --all, not both")
            selected = list(queue_map)
        else:
            selected = [part.strip() for part in queues.split(",")] if queues else ["default"]
            if any(not name for name in selected):
                raise QueueError("Queue names must not be empty")
            if len(selected) != len(set(selected)):
                raise QueueError("A queue may be specified only once")
            for name in selected:
                if name not in queue_map:
                    raise QueueError(f"Queue does not exist: {name}")
    except QueueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    resolved_base, base_error = _resolve_queue_base(
        project_root, base_branch, protocol_obj, selected,
    )
    if base_error:
        print(f"Error: {base_error}", file=sys.stderr)
        return 1
    from snodo.cli.commands.queue_preflight import checkout_warnings
    for warning in checkout_warnings(project_root, resolved_base):
        print(f"Warning: {warning}", file=sys.stderr)
    previous_base, pin_error = _pin_queue_base(resolved_base)
    if pin_error:
        print(f"Error: {pin_error}", file=sys.stderr)
        return 1
    print(f"Base branch: {resolved_base}")
    pinned_base = resolved_base

    def run_named_queue(queue_name: str) -> int:
        try:
            with store.lock(queue_name):
                return _run_queue(store, queue_name, project_root, _run_plan, RunArgs,
                                  protocol, mock, skip_blocked, concurrency,
                                  protocol_config=protocol_obj, token_stats=token_stats,
                                  pinned_base=pinned_base)
        except QueueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    from snodo.infrastructure import cloud_liveness
    try:
        cloud_liveness.install()
        try:
            if not all_queues and len(selected) > 1:
                with ThreadPoolExecutor(max_workers=len(selected)) as pool:
                    results = list(pool.map(run_named_queue, selected))
                return 1 if any(results) else 0
            results = [run_named_queue(name) for name in selected]
            return 1 if any(results) else 0
        finally:
            cloud_liveness.uninstall()
    finally:
        try:
            push_pending_events(project_root)
        except Exception:  # noqa: BLE001 — an end push must not break a queue run
            _logger.debug("queue end cloud push skipped", exc_info=True)
        _restore_queue_base(previous_base)


def _run_queue(store, queue_name, project_root, run_plan, run_args, protocol, mock,
               non_blocking: bool, concurrency: int, protocol_config=None,
               token_stats: bool = False, base_branch: str | None = None,
               pinned_base: str | None = None) -> int:
    """Run one locked queue and report its outcome and duration."""
    started = time.monotonic()
    outcome = "failed"
    try:
        code = _run_queue_locked(
            store, queue_name, project_root, run_plan, run_args, protocol, mock,
            non_blocking, concurrency, protocol_config=protocol_config,
            token_stats=token_stats, base_branch=base_branch, pinned_base=pinned_base,
        )
        if code == 0:
            outcome = "completed"
        return code
    finally:
        try:
            duration_ms = max(0.0, (time.monotonic() - started) * 1000.0)
        except Exception as exc:
            _telemetry_failure("duration", exc)
            duration_ms = None
        _record_queue_run(queue_name, outcome, duration_ms)


def _run_queue_locked(store, queue_name, project_root, run_plan, run_args, protocol, mock,
                      non_blocking: bool, concurrency: int, protocol_config=None,
                      token_stats: bool = False, base_branch: str | None = None,
                      pinned_base: str | None = None) -> int:
    """Run one locked queue with one pinned base and restore the environment."""
    previous_base = None
    pinned_here = False
    if pinned_base is None:
        try:
            recorded = _read_queue_record(project_root, queue_name)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        has_selection = base_branch is not None or bool(_protocol_base_branch(protocol_config))
        has_record = bool(_recorded_base_branch(recorded))
        resolved, error = _resolve_queue_base(
            project_root, base_branch, protocol_config, [queue_name],
        )
        if error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        previous_base, conflict = _pin_queue_base(resolved)
        if conflict:
            print(f"Error: {conflict}", file=sys.stderr)
            return 1
        pinned_here = True
        pinned_base = resolved
        if has_selection or has_record:
            from snodo.cli.commands.queue_preflight import checkout_warnings
            for warning in checkout_warnings(project_root, resolved):
                print(f"Warning: {warning}", file=sys.stderr)
            print(f"Base branch: {resolved}")
    try:
        return _run_queue_body(
            store, queue_name, project_root, run_plan, run_args, protocol, mock,
            non_blocking, concurrency, protocol_config=protocol_config,
            token_stats=token_stats, pinned_base=pinned_base,
        )
    finally:
        if pinned_here:
            _restore_queue_base(previous_base)


def _run_queue_body(store, queue_name, project_root, run_plan, run_args, protocol, mock,
                    non_blocking: bool, concurrency: int, protocol_config=None,
                    token_stats: bool = False, pinned_base: str | None = None) -> int:
    """Run one locked queue, following the queue's current order."""
    initial = store.list_queues().get(queue_name, [])
    queue_branch = None
    queue_meta = _queue_meta_path(project_root, queue_name)
    from snodo.infrastructure.state import read_state
    state = read_state(project_root)
    policy = protocol_config or protocol
    mode = state.current_mode or getattr(policy, "initial_mode", None)
    delivery = policy.delivery_for(mode) if hasattr(policy, "delivery_for") else "local_merge"
    if delivery in {"change_request", "push_branch"} and initial:
        try:
            from snodo.infrastructure.state import atomic_update_json
            from snodo.infrastructure.worktree import _name_component, worktree_dir
            from snodo.tools.git import open_repo, resolve_base_branch_to_pin
            state = json.loads(queue_meta.read_text()) if queue_meta.exists() else {}
            queue_branch = state.get("branch")
            recorded_base = _recorded_base_branch(state)
            if recorded_base and pinned_base and recorded_base != pinned_base:
                print(
                    f"Error: Queue base is already recorded as {recorded_base!r}; "
                    f"refusing to switch to {pinned_base!r}",
                    file=sys.stderr,
                )
                return 1
            base_ref = recorded_base or pinned_base
            if not base_ref:
                base_ref = resolve_base_branch_to_pin(str(project_root), None)
            if not queue_branch:
                with open_repo(str(project_root)) as repo:
                    base_sha = repo.commit(base_ref).hexsha
                    queue_branch = f"queue/{_name_component(queue_name)}/integration"
                    queue_path = worktree_dir(str(project_root)) / "queues" / _name_component(queue_name) / "integration"
                    queue_path.parent.mkdir(parents=True, exist_ok=True)
                    if queue_branch not in repo.heads:
                        repo.git.worktree("add", str(queue_path), "-b", queue_branch, base_ref)
                    elif not queue_path.exists():
                        repo.git.worktree("add", str(queue_path), queue_branch)
                atomic_update_json(queue_meta.parent, queue_meta.name,
                                   lambda data: data.update(
                                       branch=queue_branch, base_sha=base_sha,
                                       base_branch=base_ref), strict=True)
            elif not recorded_base:
                atomic_update_json(queue_meta.parent, queue_meta.name,
                                   lambda data: data.update(base_branch=base_ref), strict=True)
            previous = os.environ.get("SNODO_QUEUE_INTEGRATION_BRANCH")
            os.environ["SNODO_QUEUE_INTEGRATION_BRANCH"] = queue_branch
        except Exception as exc:
            print(f"Queue integration setup failed: {exc}", file=sys.stderr)
            return 1
    else:
        previous = None
    # Re-read the queue for every scheduling decision.  A plan that was
    # attempted in this run must not be selected again: in particular, a
    # failed plan remains queued in non-blocking mode.
    attempted: set[str] = set()
    run_plans: list[str] = []
    failed = False
    while True:
        current = store.list_queues().get(queue_name, [])
        pending = [plan for plan in current if plan not in attempted]
        if not pending:
            break
        if concurrency == 1:
            plan = pending[0]
            attempted.add(plan)
            run_plans.append(plan)
            if _plan_is_running(project_root, plan):
                print(f"Queue '{queue_name}' stopped: plan '{plan}' is already running.")
                failed = True
                break
            code = run_plan(run_args(
                plan=plan, protocol=protocol, mock=mock,
                trigger="queue", queue=queue_name, token_stats=token_stats,
            ))
            if code == 0:
                _remove_finished_plan(store, plan)
                continue
            task, reason = _failure_detail(project_root, plan)
            if non_blocking:
                print(
                    f"Queue '{queue_name}' plan '{plan}' did not finish; "
                    f"continuing with the next plan, task '{task}': {reason}"
                )
            else:
                print(f"Queue '{queue_name}' stopped at plan '{plan}', task '{task}': {reason}")
            failed = True
            if not non_blocking:
                break
            continue

        batch = pending[:concurrency]
        attempted.update(batch)
        run_plans.extend(batch)
        running = [plan for plan in batch if _plan_is_running(project_root, plan)]
        if running:
            for plan in running:
                print(f"Queue '{queue_name}' stopped: plan '{plan}' is already running.")
            failed = True
            break
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            futures = {
                pool.submit(run_plan, run_args(
                    plan=plan, protocol=protocol, mock=mock,
                    trigger="queue", queue=queue_name, token_stats=token_stats,
                )): plan
                for plan in batch
            }
            outcomes = [(plan, future.result()) for future, plan in futures.items()]
        stop_after_batch = False
        for plan, code in outcomes:
            if code == 0:
                _remove_finished_plan(store, plan)
            else:
                task, reason = _failure_detail(project_root, plan)
                if non_blocking:
                    print(
                        f"Queue '{queue_name}' plan '{plan}' did not finish; "
                        f"continuing with the next plan, task '{task}': {reason}"
                    )
                else:
                    print(f"Queue '{queue_name}' stopped at plan '{plan}', task '{task}': {reason}")
                failed = True
                if not non_blocking:
                    stop_after_batch = True
        if stop_after_batch:
            break
    if queue_branch and not failed and not store.list_queues().get(queue_name):
        from snodo.cli.commands.run_merge import _deliver_plan_integration
        from snodo.infrastructure.audit import get_audit_log
        from snodo.project import get_project_id
        project_id, _ = get_project_id(str(project_root))
        delivered = False
        if delivery in {"push_branch", "change_request"}:
            try:
                from snodo.tools.git import open_repo
                from snodo.cli.commands.plan_run import _remote_branch_matches
                with open_repo(str(project_root)) as repo:
                    local_sha = repo.commit(queue_branch).hexsha
                    remote = getattr(policy.execution, "delivery_remote", "origin")
                    delivered = _remote_branch_matches(repo, remote, queue_branch, local_sha)
            except Exception:
                delivered = False
        result = 0 if delivered else _deliver_plan_integration(
            str(project_root), queue_branch, queue_name,
            "Plans: " + ", ".join(run_plans), policy, mode,
            get_audit_log(project_id=project_id),
        )
        if result:
            failed = True
        else:
            queue_meta.unlink(missing_ok=True)
    if queue_branch:
        if previous is None:
            os.environ.pop("SNODO_QUEUE_INTEGRATION_BRANCH", None)
        else:
            os.environ["SNODO_QUEUE_INTEGRATION_BRANCH"] = previous
    return 1 if failed else 0


def _remove_finished_plan(store, plan: str) -> None:
    """Take a finished plan off its queue, accepting that it is already gone.

    Another command, dashboard or agent may list or remove a completed plan
    between the plan ending and this call. Only "not queued" is accepted; a
    queue record that cannot be read or written still raises.
    """
    from snodo.infrastructure.queue_store import QueueError

    try:
        store.remove(plan)
    except QueueError as exc:
        if str(exc) != f"Plan is not queued: {plan}":
            raise


def _plan_is_running(project_root: Path, plan: str) -> bool:
    plan_dir = project_root / ".snodo" / "plans" / plan
    plan_status = plan_dir / "status.json"
    try:
        tasks = json.loads(plan_status.read_text()).get("tasks", {})
        if any(
            (value.get("status") if isinstance(value, dict) else value)
            in {"running", "in_progress"}
            for value in tasks.values()
        ):
            return True
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        from snodo.jobs import JobError, JobManager

        manager = JobManager(str(project_root))
        jobs_dir = manager.jobs_dir
        if not jobs_dir.exists():
            return False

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
                if not isinstance(task, dict) or task.get("plan_name") != plan:
                    continue
                state = manager._load_state(entry)
            except (JobError, json.JSONDecodeError, OSError):
                continue
            if isinstance(state, dict) and state.get("status") in {"queued", "running"}:
                return True
        return False
    except (ValueError, OSError):
        return False


def _failure_detail(project_root: Path, plan: str) -> tuple[str, str]:
    plan_dir = project_root / ".snodo" / "plans" / plan
    try:
        plan_data = yaml.safe_load((plan_dir / "plan.yml").read_text()) or {}
        status_path = plan_dir / "status.json"
        status = json.loads(status_path.read_text()) if status_path.exists() else {}
        task_states = status.get("tasks", {})
        tasks = [str(task) for wave in plan_data.get("waves", []) for task in wave.get("tasks", [])]
        for task in tasks:
            value = task_states.get(task, {})
            state = value.get("status") if isinstance(value, dict) else value
            if state in {"blocked", "errored", "unmerged"}:
                reason = value.get("reason") or value.get("error") or state
                return task, str(reason)
        for task in tasks:
            value = task_states.get(task, {})
            state = value.get("status") if isinstance(value, dict) else value
            if state != "completed":
                return task, f"{state or 'not completed'} (plan runner exited unsuccessfully)"
        if tasks:
            return (
                "(plan)",
                "all tasks completed but plan delivery did not finish; "
                f"check `snodo plan status {plan}` and the delivery refusal text printed above",
            )
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return "(plan)", "plan runner exited unsuccessfully"
