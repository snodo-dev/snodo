"""Plan command - Manage plans.

FILE: snodo/cli/commands/plan_cmd.py
"""

import logging
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional, Set

import typer

_logger = logging.getLogger(__name__)


def exec_option(name: str):
    """Return a shared ``snodo plan run`` execution option.

    Delegates to the single declaration in ``run_cmd`` so ``plan run`` exposes
    exactly the execution options ``snodo run`` does (Fixes #186).
    """
    from snodo.cli.commands.run_cmd import _execution_option
    return _execution_option(name)


# ---------------------------------------------------------------------------
# Self-registering Typer app (discovered by snodo/cli/main.py discovery loop)
# ---------------------------------------------------------------------------

COMMAND_NAME = "plan"

app = typer.Typer(invoke_without_command=True, help="Manage plans")


@app.callback()
def _plan_callback(ctx: typer.Context):
    """Manage plans."""
    if ctx.invoked_subcommand is None:
        print(ctx.get_help())


@app.command("list")
def plan_list(
    json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
    tree: bool = typer.Option(False, "--tree", help="Expand plans into waves and tasks"),
):
    """List all plans."""
    args = SimpleNamespace(plan_action="list", json=json, tree=tree)
    return plan_command(args)


@app.command("status")
def plan_status(
    name: str = typer.Argument(..., help="Plan name"),
    run_summary: bool = typer.Option(False, "--run-summary", help="Summarize the latest run"),
    json_output: bool = typer.Option(False, "--json", help="Emit run summary as JSON (requires --run-summary)"),
):
    """Show plan progress."""
    args = SimpleNamespace(plan_action="status", name=name, run_summary=run_summary, json_output=json_output)
    return plan_command(args)


@app.command("create")
def plan_create(
    description: str = typer.Argument(..., help="Intent/goal description for the plan"),
    plan_name: Optional[str] = typer.Option(
        None, "--name", "-n", help="Plan name (auto-generated if omitted)",
    ),
    protocol: str = typer.Option(
        ".snodo/protocol.yml", "--protocol", help="Path to protocol file",
    ),
    model: Optional[str] = typer.Option(
        None, "--model", "-m", help="Model to use",
    ),
    mock: bool = typer.Option(
        False, "--mock", help="Use mock coder instead of real LLM",
    ),
):
    """Create a new plan from an intent description."""
    args = SimpleNamespace(
        plan_action="create", description=description,
        plan_name=plan_name, protocol=protocol, model=model, mock=mock,
    )
    return plan_command(args)



@app.command("validate")
def plan_validate(
    name: str = typer.Argument(..., help="Plan name"),
    json_output: bool = typer.Option(
        False, "--json", help="Output validation result as JSON",
    ),
    protocol: str = typer.Option(
        ".snodo/protocol.yml", "--protocol", help="Path to protocol file",
    ),
):
    """Validate a plan's structure and spec files."""
    args = SimpleNamespace(
        plan_action="validate", name=name, json_output=json_output, protocol=protocol,
    )
    return plan_command(args)



@app.command("run")
def plan_run(
    name: str = typer.Argument(..., help="Plan name to execute"),
    wave: Optional[int] = exec_option("wave"),
    interactive: bool = exec_option("interactive"),
    protocol: str = typer.Option(
        ".snodo/protocol.yml", "--protocol", help="Path to protocol file",
    ),
    model: Optional[str] = exec_option("model"),
    coder: Optional[str] = exec_option("coder"),
    mode: Optional[str] = exec_option("mode"),
    module: Optional[str] = exec_option("module"),
    verbose: bool = exec_option("verbose"),
    mock: bool = exec_option("mock"),
    retain_worktree: bool = exec_option("retain_worktree"),
    fresh_start: bool = exec_option("fresh_start"),
    no_isolation: bool = exec_option("no_isolation"),
    fixture: Optional[str] = exec_option("fixture"),
    base_branch: Optional[str] = exec_option("base_branch"),
    token_stats: bool = exec_option("token_stats"),
):
    """Execute a plan's tasks through the protocol loop."""
    from snodo.cli.commands.run_cmd import RunArgs

    args = RunArgs(
        plan=name, wave=wave, interactive=interactive,
        protocol=protocol, model=model, coder=coder, mode=mode, module=module,
        verbose=verbose, mock=mock,
        fresh_start=fresh_start,
        retain_worktree=retain_worktree, no_isolation=no_isolation, fixture=fixture,
        base_branch=base_branch, token_stats=token_stats,
    )
    return _plan_run(args)


@app.command("add-task")
def plan_add_task(
    plan: str = typer.Argument(..., help="Plan name"),
    task_id: str = typer.Argument(..., help="Task ID, e.g. 1.1_models"),
    spec_file: str = typer.Option(..., "--spec-file", help="Path to the task spec file"),
    parent: Optional[str] = typer.Option(
        None, "--parent", help="Parent task reference (plan-scoped)",
    ),
    replace: bool = typer.Option(
        False, "--replace", help="Overwrite an existing task spec",
    ),
    module: Optional[str] = typer.Option(
        None, "--module", help="Declared module scope for a task confined to one module",
    ),
):
    """Add a task to a plan from a spec file."""
    args = SimpleNamespace(
        plan_action="add-task", plan=plan, task_id=task_id,
        spec_file=spec_file, parent=parent, replace=replace, module=module,
    )
    return plan_command(args)


@app.command("add-wave")
def plan_add_wave(
    plan: str = typer.Argument(..., help="Plan name"),
    id: str = typer.Argument(..., help="Wave id (integer)"),
    depends_on: Optional[str] = typer.Option(
        None, "--depends-on", help="Comma-separated wave ids this wave depends on",
    ),
):
    """Add a wave to a plan."""
    args = SimpleNamespace(
        plan_action="add-wave", plan=plan, id=id, depends_on=depends_on,
    )
    return plan_command(args)


@app.command("delete")
def plan_delete(
    name: str = typer.Argument(..., help="Plan name"),
    force: bool = typer.Option(
        False, "--force", help="Delete even if tasks are completed or in progress",
    ),
):
    """Delete a plan directory."""
    args = SimpleNamespace(plan_action="delete", name=name, force=force)
    return plan_command(args)


def plan_command(args) -> int:
    """Manage plans."""
    from snodo.mcp.planner import PlannerMCP
    from snodo.infrastructure.paths import require_project_root

    project_root = require_project_root()

    try:
        planner = PlannerMCP(project_root)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if args.plan_action == "list":
        return _plan_list(planner, args)
    elif args.plan_action == "status":
        return _plan_status(planner, args.name, run_summary=getattr(args, "run_summary", False),
                            json_output=getattr(args, "json_output", False))
    elif args.plan_action == "create":
        return _plan_create(planner, args)
    elif args.plan_action == "validate":
        json_out = getattr(args, "json_output", False)
        protocol = getattr(args, "protocol", ".snodo/protocol.yml")
        completion_fn = getattr(args, "completion_fn", None)
        return _plan_validate(
            planner, args.name, json_output=json_out,
            protocol_path=protocol, completion_fn=completion_fn,
        )
    elif args.plan_action == "run":
        return _plan_run(args)
    elif args.plan_action == "add-task":
        return _plan_add_task(planner, args)
    elif args.plan_action == "add-wave":
        return _plan_add_wave(planner, args)
    elif args.plan_action == "delete":
        return _plan_delete(planner, args)
    else:
        print("Unknown plan action. Use: list, status, create, validate, run, add-task, add-wave, delete", file=sys.stderr)
        return 1


_PLAN_STATUSES = ("pending", "in_progress", "completed", "blocked", "errored", "unmerged")


def _status_value(entry: Any) -> str:
    value = entry.get("status", "pending") if isinstance(entry, dict) else entry
    # Older task records used these names. They are presentation aliases, not
    # additional plan states.
    return {"failed": "errored", "running": "in_progress", "merged": "completed"}.get(
        str(value), str(value)
    )


def _derived_plan_status(statuses: list[str]) -> str:
    if not statuses:
        return "pending"
    for status in ("errored", "blocked", "unmerged", "in_progress"):
        if status in statuses:
            return status
    return "completed" if all(s == "completed" for s in statuses) else "pending"


def _summary(intent: Any) -> str:
    return " ".join(str(intent or "").split())


def _activity_timestamp(plan_dir: Path, status_data: dict, project_root: Path, plan_name: str) -> float:
    """Return the latest activity timestamp available for a plan."""
    stamps = []
    for path in (plan_dir / "plan.yml", plan_dir / "status.json"):
        try:
            stamps.append(path.stat().st_mtime)
        except OSError:
            pass
    for entry in status_data.get("tasks", {}).values():
        if isinstance(entry, dict):
            for key in ("updated_at", "completed_at", "started_at", "timestamp"):
                value = entry.get(key)
                if isinstance(value, (int, float)):
                    stamps.append(float(value))
                elif isinstance(value, str):
                    try:
                        stamps.append(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
                    except ValueError:
                        pass
    try:
        from snodo.jobs import JobManager
        for job in JobManager(str(project_root)).list_jobs():
            if job.get("plan") == plan_name:
                value = job.get("updated_at", job.get("created_at"))
                if isinstance(value, (int, float)):
                    stamps.append(float(value))
    except Exception as e:
        _logger.debug("Could not inspect activity for plan %s: %s", plan_name, e)
    return max(stamps, default=0.0)


def _unassigned_tasks(project_root: Path, planned: set[str]) -> list[dict]:
    """Collect standalone task records, which do not live under a plan."""
    tasks: dict[str, dict] = {}
    task_root = project_root / ".snodo" / "tasks"
    if task_root.is_dir():
        for task_dir in task_root.iterdir():
            state_file = task_dir / "state.json"
            if not state_file.is_file() or task_dir.name in planned:
                continue
            try:
                state = json.loads(state_file.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(state, dict):
                last_active = state.get("updated_at") or state.get("started_at")
                if isinstance(last_active, (int, float)):
                    last_active = datetime.fromtimestamp(last_active, timezone.utc).isoformat()
                tasks[task_dir.name] = {
                    "task": task_dir.name,
                    "status": _status_value(state),
                    "last_active": last_active,
                }
    try:
        from snodo.jobs import JobManager
        for job in JobManager(str(project_root)).list_jobs():
            task = job.get("task_ref") or job.get("task_id")
            if task and not job.get("plan") and task not in planned:
                tasks.setdefault(task, {"task": task, "status": _status_value(job)})
    except Exception as e:
        _logger.debug("Could not inspect standalone tasks: %s", e)
    return [tasks[key] for key in sorted(tasks)]


def _age_label(last_active: str | None) -> str:
    """Format an ISO activity timestamp like the worktree list age column."""
    if not last_active:
        return "never"
    try:
        active = datetime.fromisoformat(last_active.replace("Z", "+00:00"))
        if active.tzinfo is None:
            active = active.replace(tzinfo=timezone.utc)
        age_days = int((datetime.now(timezone.utc) - active).total_seconds() // 86400)
    except (AttributeError, TypeError, ValueError):
        return "never"
    return f"{age_days}d ago"


def _plan_list(planner, args=None) -> int:
    """List plans as concise, newest-first facts."""
    args = args or SimpleNamespace()
    project_root = Path(planner.project_root)
    facts = []
    planned_tasks: set[str] = set()
    for p in planner.list_plans():
        plan_dir = planner.plans_dir / p["name"]
        plan = None
        try:
            status_data = planner.get_status(p["name"])
        except Exception:
            status_data = {"tasks": {}}
        statuses = []
        for task_id in status_data.get("tasks", {}):
            planned_tasks.add(task_id)
            statuses.append(_status_value(status_data["tasks"][task_id]))
        # Include tasks declared in waves even when status.json is old.
        try:
            plan = planner.get_plan(p["name"])
            for wave in plan.waves:
                for task_id in wave.tasks:
                    planned_tasks.add(task_id)
                    if task_id not in status_data.get("tasks", {}):
                        statuses.append("pending")
        except Exception as e:
            _logger.debug("Could not load plan hierarchy for %s: %s", p["name"], e)
        active = _activity_timestamp(plan_dir, status_data, project_root, p["name"])
        counts = {s: statuses.count(s) for s in _PLAN_STATUSES}
        total = len(statuses)
        fact = {
            "name": p["name"],
            "summary": _summary(p.get("intent")),
            "last_active": datetime.fromtimestamp(active, timezone.utc).isoformat() if active else None,
            "progress": {"completed": counts["completed"], "total": total},
            "status": _derived_plan_status(statuses),
            "wave_count": p.get("wave_count", 0),
            "task_count": total,
            "waves": [
                {"id": w.id, "tasks": list(w.tasks)} for w in getattr(plan, "waves", [])
            ] if plan is not None else [],
        }
        intent_ref = getattr(plan, "intent_ref", None) if plan is not None else None
        if intent_ref is not None:
            fact["intent_ref"] = intent_ref
        facts.append(fact)
    facts.sort(key=lambda item: item["last_active"] or "", reverse=True)
    unassigned = _unassigned_tasks(project_root, planned_tasks)
    if getattr(args, "json", False):
        from snodo.cli.json_output import emit_json, schema_name
        return emit_json({"schema": schema_name("plan"), "ok": True, "plans": facts, "unassigned_tasks": unassigned})
    if not facts and not unassigned:
        print("No plans found.")
        return 0
    from rich.console import Console
    from rich.table import Table
    from snodo.cli.commands.task_specs import spec_excerpt as _spec_excerpt
    table = Table(title="Plans")
    for column in ("PLAN", "SUMMARY", "AGE", "LAST ACTIVE", "PROGRESS", "STATUS"):
        table.add_column(column)
    for item in facts:
        active = item["last_active"] or "never"
        if active != "never":
            active = active.replace("T", " ").split("+", 1)[0]
        plan_name = item["name"]
        if item.get("intent_ref") is not None:
            plan_name = f'{plan_name} ({item["intent_ref"]})'
        row = [plan_name, _spec_excerpt(item["summary"]), _age_label(item["last_active"]), active,
               f'{item["progress"]["completed"]}/{item["progress"]["total"]}', item["status"]]
        table.add_row(*row)
    if unassigned:
        for task in unassigned:
            table.add_row(
                f'(unassigned) {task["task"]}', "", _age_label(task.get("last_active")),
                task.get("last_active") or "never", "-", task["status"],
            )
    console = Console(file=sys.stdout, markup=False, highlight=False)
    if getattr(args, "tree", False):
        for item in facts:
            intent_suffix = f" (intent ref: {item['intent_ref']})" if item.get("intent_ref") else ""
            print(f"{item['name']} [{item['status']}]{intent_suffix}")
            for wave in item["waves"]:
                print(f"  Wave {wave['id']}")
                for task in wave["tasks"]:
                    print(f"    {task}")
        for task in unassigned:
            print(f"(unassigned) {task['task']}: {task['status']}")
    else:
        print("Inspect a plan with: snodo plan status <name>")
        if getattr(sys.stdout, "isatty", lambda: False)():
            with console.pager():
                console.print(table)
        else:
            console.print(table)
            for item in facts:
                if item.get("intent_ref") is not None:
                    print(f"Intent ref: {item['name']} = {item['intent_ref']}")
    return 0


def _plan_status(planner, name: str, run_summary: bool = False, json_output: bool = False) -> int:
    """Show plan progress."""
    from snodo.mcp.planner import PlannerError

    try:
        plan_data = planner.get_plan(name)
        status_data = planner.get_status(name)
    except PlannerError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if run_summary:
        return _plan_run_summary(planner, name, plan_data, json_output)

    tasks = status_data.get("tasks", {})
    print(f"Plan: {plan_data.get('name', name)}")
    print(f"Intent: {plan_data.get('intent', 'N/A')}")
    if plan_data.get("intent_ref") is not None:
        print(f"Intent ref: {plan_data['intent_ref']}")
    print()

    plan_job_id, task_jobs = _plan_job_index(planner.project_root, name)
    _print_plan_waves(plan_data.get("waves", []), tasks, task_jobs)
    _print_plan_summary(tasks)

    # Status is a snapshot; following the plan is one command that already
    # exists. Point at it rather than growing a second way to watch here.
    if plan_job_id:
        print()
        print(f"Follow this plan live: snodo logs {plan_job_id} --watch")
    return 0


def _plan_run_summary(planner, name: str, plan_data: Any, json_output: bool) -> int:
    """Report metrics from the latest persisted run for a plan."""
    from snodo.cli.json_output import emit_json, schema_name
    from snodo.jobs import JobManager, index_plan_jobs
    from snodo.run_statistics import apply_hand_record, summarize_task

    project_root = Path(planner.project_root)
    plan_status_path = project_root / ".snodo" / "plans" / name / "status.json"
    plan_tasks: dict[str, Any] = {}
    try:
        plan_status = json.loads(plan_status_path.read_text())
        if isinstance(plan_status, dict) and isinstance(plan_status.get("tasks"), dict):
            plan_tasks = plan_status["tasks"]
    except (OSError, json.JSONDecodeError):
        pass
    plan_job_id, task_jobs = index_plan_jobs(str(project_root), name)
    if not plan_job_id:
        payload = {"schema": schema_name("plan_run_summary"), "plan": name, "run_job_id": None,
                   "tasks": [], "task_count": 0, "totals": {"attempts": 0, "tokens": 0,
                   "duration_seconds": 0, "cost_usd": None, "delivered": 0}}
        return emit_json(payload) if json_output else (print(f"No run found for plan '{name}'.") or 0)

    manager = JobManager(str(project_root))
    task_ids = [task for wave in plan_data.get("waves", []) for task in wave.get("tasks", [])]
    summaries = []
    for task_id in task_ids:
        job = task_jobs.get(task_id)
        state = {}
        if job:
            try:
                state = manager._load_state(manager.jobs_dir / job["id"])
            except Exception:
                state = {}
        task_state_path = project_root / ".snodo" / "tasks" / task_id / "state.json"
        try:
            task_state = json.loads(task_state_path.read_text())
            if isinstance(task_state, dict):
                state = {**state, **task_state}
        except (OSError, json.JSONDecodeError):
            pass
        if state.get("duration_seconds") is None and job:
            state["duration_seconds"] = job.get("duration_seconds")
        outcome = summarize_task(task_id, state)
        outcome = apply_hand_record(outcome, plan_tasks.get(task_id))
        summaries.append(outcome.__dict__)
    costs = [item["cost_usd"] for item in summaries if item["cost_usd"] is not None]
    totals = {
        "attempts": sum(item["attempts"] for item in summaries),
        "tokens": sum(item["tokens"] or 0 for item in summaries),
        "duration_seconds": sum(item["duration_seconds"] or 0 for item in summaries),
        "cost_usd": sum(costs) if costs else None,
        "unknown_cost_runs": sum(item["cost_usd"] is None for item in summaries),
        "delivered": sum(item["delivered"] for item in summaries),
    }
    payload = {"schema": schema_name("plan_run_summary"), "plan": name, "run_job_id": plan_job_id,
               "tasks": summaries, "task_count": len(summaries), "totals": totals}
    if json_output:
        return emit_json(payload)
    print(f"Run: {plan_job_id}")
    for item in summaries:
        cost = f"${item['cost_usd']:.4f}" if item["cost_usd"] is not None else "unknown"
        duration = item["duration_seconds"] if item["duration_seconds"] is not None else "unknown"
        tokens = item["tokens"] if item["tokens"] is not None else "unknown"
        print(f"{item['task_id']}: outcome={item['outcome'] or 'unknown'}, halt={item['halt_type'] or 'unknown'}, "
              f"attempts={item['attempts']}, duration={duration}s, tokens={tokens}, cost={cost}, "
              f"delivered={'yes' if item['delivered'] else 'no'}")
    cost_total = f"${totals['cost_usd']:.4f}" if totals["cost_usd"] is not None else "unknown"
    print(f"Totals: tasks={len(summaries)}, attempts={totals['attempts']}, tokens={totals['tokens']}, "
          f"duration={totals['duration_seconds']}s, cost={cost_total}, delivered={totals['delivered']}")
    return 0


def _plan_job_index(project_root, plan_name: str) -> tuple[Optional[str], dict]:
    """Map a plan to its run job and each task to the child job that ran it.

    The status view reads task state from disk, which never mentions that a
    job exists: a blocked row gave the reader no thread to pull. The engine
    already records it — the plan's run job carries ``plan``, each child
    carries ``parent_job`` — so read those records back and hand the ids to
    the row that needs them. Returns ``(latest_plan_job_id, {task_id: job_id})``
    or ``(None, {})`` when no job ran.
    """
    from snodo.jobs import index_plan_jobs

    plan_job_id, task_jobs = index_plan_jobs(str(project_root), plan_name)
    return plan_job_id, {task_id: job["id"] for task_id, job in task_jobs.items()}


def _plan_create(planner, args) -> int:
    """Create a new plan from an intent description."""
    description = getattr(args, "description", "")
    plan_name = getattr(args, "plan_name", None)

    if not description:
        print("Error: plan description is required", file=sys.stderr)
        return 1

    from snodo.mcp.planner import PlannerError

    # Auto-generate name from description if not provided
    if not plan_name:
        plan_name = description.lower().replace(" ", "_")[:40].rstrip("_")

    try:
        plan_data = planner.decompose(description, plan_name)
    except PlannerError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(f"Plan created: {plan_name}")
    print(f"  Intent: {description}")
    waves = plan_data.get("waves", [])
    print(f"  Waves: {len(waves)}")
    print(f"  Tasks: {sum(len(w.get('tasks', [])) for w in waves)}")
    return 0


def _print_plan_waves(waves: list, tasks: dict,
                      task_jobs: Optional[dict] = None) -> None:
    """Print wave and task details.

    A row that needs a look (blocked, errored, unmerged, in progress) carries
    the real command that reaches its logs, so the id a reader needs is beside
    the row it describes. Healthy and never-run rows stay free of that noise.
    """
    from snodo.mcp.status import status_marker

    task_jobs = task_jobs or {}
    for wave in waves:
        wave_id = wave.get("id")
        deps = wave.get("depends_on", [])
        dep_str = f" (depends on: {', '.join(str(d) for d in deps)})" if deps else ""
        print(f"  Wave {wave_id}{dep_str}:")
        for task_id in wave.get("tasks", []):
            raw = tasks.get(task_id, "pending")
            state = raw["status"] if isinstance(raw, dict) else raw
            marker = status_marker(state)
            job_id = task_jobs.get(task_id)
            if job_id and state not in ("completed", "pending"):
                print(f"    [{marker}] {task_id}: {state}  ->  snodo logs {job_id}")
            else:
                print(f"    [{marker}] {task_id}: {state}")
    print()


def _print_plan_summary(tasks: dict) -> None:
    """Print plan progress summary."""
    total = len(tasks)
    done = sum(1 for s in tasks.values() if (s["status"] if isinstance(s, dict) else s) == "completed")
    blocked = sum(1 for s in tasks.values() if (s["status"] if isinstance(s, dict) else s) == "blocked")
    errored = sum(1 for s in tasks.values() if (s["status"] if isinstance(s, dict) else s) == "errored")
    unmerged = sum(1 for s in tasks.values() if (s["status"] if isinstance(s, dict) else s) == "unmerged")
    print(f"Progress: {done}/{total} completed", end="")
    if unmerged:
        print(f", {unmerged} unmerged", end="")
    if blocked:
        print(f", {blocked} blocked", end="")
    if errored:
        print(f", {errored} errored", end="")
    print()


def _is_spec_only_validator(v: Any) -> bool:
    """Return True if *v* evaluates the spec prose alone without repository access.

    A validator is eligible iff:
    1. It explicitly declares that it judges the specification (judges_spec: true,
       established in ADR 023).
    2. It declares no repository read tools (tools list is empty).
    3. Its evaluation phase is pre_execute.
    4. It declares no tooling commands (e.g. test_command).

    Requiring judges_spec and no tools prevents running repo-dependent judges
    against a repo they cannot see (Fixes #350).
    """
    return bool(
        getattr(v, "judges_spec", False)
        and not getattr(v, "tools", None)
        and getattr(v, "evaluation_phase", "pre_execute") == "pre_execute"
        and not getattr(v, "tooling", {}).get("test_command")
    )


def _judge_plan_specs(
    planner: Any,
    plan_dir: Path,
    protocol_path: Optional[str] = ".snodo/protocol.yml",
    completion_fn: Any = None,
) -> List[str]:
    """Run eligible spec-only validators against task specs in *plan_dir*.

    A verdict reached at plan-validate time is advice, not a gate: it produces
    advisory warnings before dispatching without blocking validation or dispatching.
    No repo-reading validators run, and plan-time verdicts are never cached for
    loop reuse (Fixes #350).
    """
    if not protocol_path:
        return []

    p_path = Path(protocol_path)
    if not p_path.is_absolute():
        p_path = Path(planner.project_root) / p_path
    if not p_path.is_file():
        return []

    try:
        from snodo.protocols import load_protocol
        protocol = load_protocol(p_path)
    except Exception as e:
        _logger.debug("Could not load protocol from %s for plan validation: %s", p_path, e)
        return []

    if protocol is None:
        return []

    mode_id = protocol.initial_mode
    mode = protocol.get_mode(mode_id)
    if mode:
        candidate_validators = [protocol.get_validator(vid) for vid in mode.validators]
        candidate_validators = [v for v in candidate_validators if v is not None]
    else:
        candidate_validators = protocol.validators

    eligible_validators = []
    seen: Set[str] = set()
    for v in candidate_validators:
        if v.validator_id not in seen and _is_spec_only_validator(v):
            seen.add(v.validator_id)
            eligible_validators.append(v)

    if not eligible_validators:
        return []

    default_model = None
    if completion_fn is None:
        try:
            from snodo.validators.runner import resolve_validator_completion
            completion_fn, default_model, _ = resolve_validator_completion()
        except Exception as e:
            _logger.debug("Could not resolve validator completion for plan validate: %s", e)
            return []
    else:
        from snodo.infrastructure.config import DEFAULT_MODEL
        default_model = DEFAULT_MODEL

    plan_file = plan_dir / "plan.yml"
    if not plan_file.is_file():
        return []

    import yaml
    try:
        with open(plan_file) as f:
            plan_data = yaml.safe_load(f) or {}
    except Exception:
        return []

    waves = plan_data.get("waves", [])
    if not isinstance(waves, list):
        return []

    from snodo.compiler.models import Severity
    from snodo.core.interfaces import Task, ValidatorResult
    from snodo.validators.context import ValidatorContext
    from snodo.validators.llm_validator import LLMValidator
    from snodo.validators.registry import _default_registry as reg
    from snodo.validators.runner import enrich_result_with_criteria

    warnings: List[str] = []
    for wave in waves:
        if not isinstance(wave, dict):
            continue
        wave_id = wave.get("id")
        tasks = wave.get("tasks", [])
        if not isinstance(tasks, list):
            continue
        wave_dir = plan_dir / f"wave_{wave_id}"
        for task_id in tasks:
            spec_file = wave_dir / f"{task_id}_task.md"
            if not spec_file.is_file():
                continue
            try:
                spec_text = spec_file.read_text(encoding="utf-8")
            except Exception as e:
                _logger.debug("Could not read spec file %s: %s", spec_file, e)
                continue

            task = Task(id=task_id, spec=spec_text)

            for v in eligible_validators:
                effective_model = v.model or default_model
                cls = reg.lookup(v.validator_type) or LLMValidator
                try:
                    instance = cls(validator_spec=v, completion_fn=completion_fn, model=effective_model)
                    ctx = ValidatorContext(
                        task=task,
                        current_mode=mode,
                        protocol=protocol,
                        completion_fn=completion_fn,
                        model=effective_model,
                        phase="pre_execute",
                        task_id=task.id,
                        verdict_cache=None,  # Do not cache plan-time verdicts for loop reuse
                    )
                    res = instance.evaluate(ctx)
                    res = enrich_result_with_criteria(res, v.criteria)
                    if v.severity_cap is not None and not getattr(res, "error", False) and res.severity is not None:
                        try:
                            if Severity(res.severity) > v.severity_cap:
                                res = ValidatorResult(
                                    validator_id=res.validator_id,
                                    severity=v.severity_cap.value,
                                    justification=res.justification,
                                    cited_criteria=res.cited_criteria,
                                    severity_original=res.severity,
                                )
                        except (ValueError, KeyError):
                            pass
                    if not getattr(res, "error", False) and res.severity in ("warn", "blocker"):
                        warnings.append(
                            f"[{task_id}] {res.validator_id} [{res.severity}]: {res.justification}"
                        )
                except Exception as e:
                    _logger.debug(
                        "Plan validate: validator %s failed on task %s: %s",
                        v.validator_id, task_id, e,
                    )
    return warnings


def _plan_validate(
    planner,
    name: str,
    json_output: bool = False,
    protocol_path: Optional[str] = ".snodo/protocol.yml",
    completion_fn: Any = None,
) -> int:
    """Validate a plan's structure and spec files."""
    from snodo.compiler.verifier import verify_plan_dir

    plan_dir = planner.plans_dir / name
    result = verify_plan_dir(plan_dir, workspace_root=planner.project_root)

    if result.passed:
        spec_warnings = _judge_plan_specs(
            planner,
            plan_dir,
            protocol_path=protocol_path,
            completion_fn=completion_fn,
        )
        result.warnings.extend(spec_warnings)

    queue_result = None
    if result.passed:
        queue_result = planner.queue_validated_plan(name)

    if json_output:
        from snodo.cli.json_output import emit_json, schema_name
        payload = {
            "schema": schema_name("plan_validate"),
            "plan": name,
            "passed": result.passed,
            "errors": result.errors,
            "warnings": result.warnings,
        }
        if queue_result is not None:
            payload.update(queue_result)
        return emit_json(payload, exit_code=0 if result.passed else 1)

    if result.warnings:
        print("Warnings:", file=sys.stderr)
        for w in result.warnings:
            print(f"  - {w}", file=sys.stderr)

    if not result.passed:
        print(f"Error: Plan verification failed for '{name}':", file=sys.stderr)
        for err in result.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"Plan '{name}' validated successfully.")
    if queue_result["already_queued"]:
        print(f"already queued in {queue_result['queue']} at position {queue_result['position']}")
    else:
        print(f"queued in {queue_result['queue']} at position {queue_result['position']}")
    return 0


def _plan_run(args) -> int:
    """Execute a plan's tasks through the protocol loop.

    Builds the same SimpleNamespace ``snodo run --plan`` builds and delegates
    to ``snodo.cli.commands.plan_run._run_plan`` (Fixes #130). Imported inside
    the function so ``snodo run --plan`` keeps working unchanged.
    """
    from snodo.cli.commands.launch_base import LaunchBaseError, pin_launch_base, restore_launch_base
    from snodo.cli.commands.plan_run import _run_plan
    from snodo.infrastructure.paths import require_project_root
    from snodo.tools.git import BASE_BRANCH_ENV, GitError

    previous_base = os.environ.get(BASE_BRANCH_ENV)
    try:
        project_root = require_project_root()
        try:
            from snodo.infrastructure.signing_keys import ensure_keypair
            if ensure_keypair():
                print("New signing keys were created for this machine.", file=sys.stderr)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(pin_launch_base(project_root, args))
        return _run_plan(args)
    except (GitError, LaunchBaseError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    finally:
        restore_launch_base(previous_base)


_TASK_ID_RE = re.compile(r"^\d+\.\d+_[A-Za-z0-9_-]+$")


def _plan_add_task(planner, args) -> int:
    """Add a task to a plan from a spec file (Fixes #130)."""
    from snodo.mcp.planner import PlannerError

    plan = getattr(args, "plan", "")
    task_id = getattr(args, "task_id", "")
    spec_file = getattr(args, "spec_file", "")
    parent = getattr(args, "parent", None)
    replace = bool(getattr(args, "replace", False))
    module_id = getattr(args, "module", None)

    if not _TASK_ID_RE.match(task_id):
        print(
            f"Error: invalid task id '{task_id}'. Expected <wave>.<seq>_<name>, "
            "e.g. 1.1_models",
            file=sys.stderr,
        )
        return 1

    spec_path = Path(spec_file)
    if not spec_path.exists():
        print(f"Error: spec file not found: {spec_file}", file=sys.stderr)
        return 1
    spec = spec_path.read_text()

    try:
        rel = planner.generate_spec(
            plan, task_id, spec,
            parent_task_ref=parent, replace=replace, module=module_id,
        )
    except PlannerError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(f"Task {task_id} added to plan {plan} (spec: {rel})")

    # The plan must remain verifiable — never silently produce a broken plan.
    from snodo.compiler.verifier import verify_plan_dir
    result = verify_plan_dir(planner.plans_dir / plan, workspace_root=planner.project_root)
    if not result.passed:
        print("Error: plan is now invalid:", file=sys.stderr)
        for err in result.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    return 0


def _plan_add_wave(planner, args) -> int:
    """Add a wave to a plan (Fixes #130)."""
    plan = getattr(args, "plan", "")
    wave_id = getattr(args, "id", "")
    depends_on = getattr(args, "depends_on", None)

    if not str(wave_id).isdigit():
        print(
            f"Error: wave id '{wave_id}' is not an integer. Wave ids are integers.",
            file=sys.stderr,
        )
        return 1
    wave_num = int(wave_id)

    deps: list = []
    if depends_on:
        for part in str(depends_on).split(","):
            part = part.strip()
            if not part.isdigit():
                print(
                    f"Error: dependency '{part}' is not an integer wave id.",
                    file=sys.stderr,
                )
                return 1
            deps.append(int(part))

    plan_dir = planner.plans_dir / plan
    if not plan_dir.exists():
        print(f"Error: plan not found: {plan}", file=sys.stderr)
        return 1

    plan_file = plan_dir / "plan.yml"
    import yaml
    with open(plan_file) as f:
        plan_data = yaml.safe_load(f) or {}
    waves = plan_data.setdefault("waves", [])

    existing = {w.get("id"): w for w in waves}

    # `plan create` scaffolds wave 1, so `add-wave 1` is the natural next
    # command — not a failure. Adding a wave that already exists is idempotent:
    # it succeeds without duplicating, and updates dependencies only when asked.
    if wave_num in existing:
        for dep in deps:
            if dep == wave_num or dep not in existing:
                print(
                    f"Error: wave {wave_num} depends on wave {dep}, which does not exist "
                    f"in plan {plan}",
                    file=sys.stderr,
                )
                return 1
        if depends_on:
            existing[wave_num]["depends_on"] = deps
            with open(plan_file, "w") as f:
                yaml.dump(plan_data, f, default_flow_style=False)
            print(f"Wave {wave_num} already exists in plan {plan}; dependencies updated")
        else:
            print(f"Wave {wave_num} already exists in plan {plan} (nothing to add)")
        return 0

    for dep in deps:
        if dep == wave_num or dep not in existing:
            print(
                f"Error: wave {wave_num} depends on wave {dep}, which does not exist "
                f"in plan {plan}",
                file=sys.stderr,
            )
            return 1

    waves.append({"id": wave_num, "depends_on": deps, "tasks": []})
    waves.sort(key=lambda w: w["id"])
    with open(plan_file, "w") as f:
        yaml.dump(plan_data, f, default_flow_style=False)

    print(f"Wave {wave_num} added to plan {plan}")

    # The plan must remain verifiable — never silently produce a broken plan.
    from snodo.compiler.verifier import verify_plan_dir
    result = verify_plan_dir(plan_dir, workspace_root=planner.project_root)
    # Empty scaffolds are intentionally incomplete while being authored. The
    # validation gate refuses them, but adding a wave must remain usable before
    # the plan has any tasks.
    errors = [
        error for error in result.errors
        if error != "Plan has no tasks in any wave"
    ]
    if errors:
        print("Error: plan is now invalid:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    return 0


def _plan_delete(planner, args) -> int:
    """Delete a plan directory (Fixes #130)."""
    name = getattr(args, "name", "")
    force = bool(getattr(args, "force", False))

    plan_dir = planner.plans_dir / name
    if not plan_dir.exists():
        print(f"Error: plan not found: {name}", file=sys.stderr)
        return 1

    if not force:
        try:
            status_data = planner.get_status(name)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        tasks = status_data.get("tasks", {})
        active = [
            tid for tid, entry in tasks.items()
            if (entry.get("status") if isinstance(entry, dict) else entry)
            in ("completed", "in_progress")
        ]
        if active:
            print(
                "Error: refusing to delete plan with active tasks: "
                + ", ".join(sorted(active))
                + ". Use --force to delete anyway.",
                file=sys.stderr,
            )
            return 1

    shutil.rmtree(plan_dir, ignore_errors=True)
    print(f"Plan '{name}' deleted.")
    return 0
