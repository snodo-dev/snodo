"""Build a read-only detail view of a live or archived plan."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from snodo.compiler.models import Plan
from snodo.infrastructure import plan_graph_delivery, validator_model_fallback
from snodo.infrastructure.intent_store import IntentStore
from snodo.infrastructure.plan_audit_events import read_plan_events
from snodo.infrastructure.plan_branch_delivery import NO_BRANCH, _existing_refs, _merged_refs, _status_for_branch
from snodo.infrastructure.plan_files import _plan_dir, _read_file
from snodo.infrastructure.plan_recons import plan_recons
from snodo.infrastructure.plan_siblings import sibling_plans
from snodo.infrastructure.plan_task_spec import _safe_name
from snodo.infrastructure.plan_task_timing import read_task_runs
from snodo.tools.git import open_repo


def delivery_for_task(project_root, plan_name, task_ref):
    """Read delivery facts through the shared reader."""
    return plan_graph_delivery.delivery_for_task(project_root, plan_name, task_ref)


def _validator_model_ids(task_models, outcomes, event_models):
    ids = []
    for mapping in (task_models, outcomes, event_models):
        if not isinstance(mapping, dict):
            continue
        for validator_id in mapping:
            if isinstance(validator_id, str) and validator_id not in ids:
                ids.append(validator_id)
    return ids


def _task_validator_labels(task_models, outcomes, event_models, validator_types):
    labels = {}
    for validator_id in _validator_model_ids(task_models, outcomes, event_models):
        validator_type = (
            validator_types.get(validator_id) if isinstance(validator_types, dict) else None
        )
        if not isinstance(validator_type, str):
            validator_type = None
        usage_model = task_models.get(validator_id) if isinstance(task_models, dict) else None
        if validator_type != "quality" and isinstance(usage_model, str) and usage_model:
            labels[validator_id] = usage_model
            continue
        label = validator_model_fallback.validator_model_label(
            validator_id,
            validator_type,
            event_models if isinstance(event_models, dict) else {},
        )
        if isinstance(label, str) and label:
            labels[validator_id] = label
    return labels


def _fill_validator_models(project, plan_name, task_ids, models, validator_types):
    if not isinstance(models, dict):
        return models
    filled = dict(models)
    for task_id in task_ids:
        try:
            facts = delivery_for_task(project, plan_name, task_id)
            if not isinstance(facts, dict):
                continue
            outcomes = facts.get("outcomes")
            if not isinstance(outcomes, dict):
                outcomes = {}
            event_models = facts.get("models")
            if not isinstance(event_models, dict):
                event_models = {}
            if task_id in filled and not isinstance(filled[task_id], dict):
                continue
            current = filled[task_id] if task_id in filled else {}
            labels = _task_validator_labels(
                current, outcomes, event_models, validator_types
            )
            if not labels and task_id not in filled:
                continue
            filled[task_id] = labels
        except Exception:
            continue
    return filled


def _build_plan_detail(project_path: str | Path, plan_name: str, now_reader=None) -> dict | None:
    if not _safe_name(plan_name):
        return None
    project = Path(project_path)
    directory = _plan_dir(project, plan_name)
    if directory is None:
        return None

    plan_data = _read_file(directory, "plan.yml", yaml.safe_load)
    status_data = _read_file(directory, "status.json", json.loads)
    # Status records may contain unrelated malformed metadata; only statuses are needed.
    raw_tasks = status_data.get("tasks")
    statuses = raw_tasks if isinstance(raw_tasks, dict) else {}
    try:
        plan = Plan.from_dict(plan_data)
    except (TypeError, ValueError, AttributeError):
        plan = Plan.from_dict({key: plan_data.get(key) for key in ("name", "intent", "intent_ref")})

    integration_data = status_data.get("integration")
    if not isinstance(integration_data, dict):
        integration_data = {}
    integration = {
        key: value if isinstance(value := integration_data.get(key), str) else None
        for key in ("branch", "base_branch", "base_sha")
    }
    delivery = NO_BRANCH
    if integration["branch"]:
        try:
            with open_repo(str(project)) as repo:
                delivery = _status_for_branch(
                    integration["branch"], _existing_refs(repo), _merged_refs(repo), raw_tasks,
                )
        except Exception:
            delivery = NO_BRANCH

    intent_text = None
    intent_created_at = None
    if plan.intent_ref:
        try:
            store = IntentStore(project)
            intent_root = (project / ".snodo" / "intents").resolve()
            intent_file = (store.directory / plan.intent_ref / "intent.json").resolve(strict=True)
            if intent_root.is_relative_to((project / ".snodo").resolve()) and intent_file.is_relative_to(intent_root):
                intent_record = store.get(plan.intent_ref)
                intent_text = intent_record["text"]
                intent_created_at = intent_record.get("created_at")
        except (OSError, UnicodeError, ValueError, RuntimeError):
            pass

    waves = [wave.model_dump() for wave in plan.waves]
    tasks = {}
    for wave in plan.waves:
        for task_id in wave.tasks:
            entry = statuses.get(task_id)
            status = entry.get("status") if isinstance(entry, dict) else entry
            tasks[task_id] = {"status": status if isinstance(status, str) and status else "pending", "wave": wave.id}
    window, events, siblings = _run_details(project, plan_name, plan.intent_ref, tasks)
    recons = []
    if intent_created_at is not None:
        until = window["start"] + 300 if window["start"] is not None else None
        try:
            recons = plan_recons(project, intent_created_at, until)
        except Exception:
            recons = []
    protocol = _read_file(project.resolve(), ".snodo/protocol.yml", yaml.safe_load)
    entries = protocol.get("validators")
    validators = {entry["validator_id"]: entry["validator_type"] for entry in entries
                  if isinstance(entry, dict) and isinstance(entry.get("validator_id"), str)
                  and isinstance(entry.get("validator_type"), str)} if isinstance(entries, list) else {}
    try:
        from snodo.infrastructure.plan_models import validator_models

        models = validator_models(project, plan_name, list(tasks))
    except Exception:
        models = {}
    try:
        filled = _fill_validator_models(project, plan_name, list(tasks), models, validators)
    except Exception:
        filled = None
    if filled is not None:
        models = filled
    try:
        from snodo.infrastructure.plan_selection import validator_selection

        selection = validator_selection(project, plan_name, list(tasks))
    except Exception:
        selection = {}
    try:
        now = now_reader(project, plan_name, tasks) if now_reader is not None else {}
    except Exception:
        now = {}
    try:
        from snodo.infrastructure.plan_usage import plan_usage

        usage = plan_usage(project, plan_name, list(tasks), since=window["start"])
    except Exception:
        usage = {}
    detail = {
        "usage": usage, "validator_models": models, "validator_selection": selection, "now": now,
        "run_window": window, "events": events, "siblings": siblings,
        "name": plan_name, "intent": plan.intent, "intent_ref": plan.intent_ref,
        "intent_text": intent_text, "integration": integration, "delivery": delivery,
        "waves": waves, "tasks": tasks, "validators": validators,
    }
    if recons:
        detail["recons"] = recons
    return detail


def _run_details(project, plan_name, intent_ref, tasks):
    """Collect read-only enrichments starting at the earliest run of this plan."""
    for task_id, task in tasks.items():
        try:
            task["runs"] = read_task_runs(project, task_id)
        except Exception:
            task["runs"] = []
    try:
        plan_events = read_plan_events(project, plan_name, [])
    except Exception:
        plan_events = []
    starts = [event["t"] for event in plan_events if event.get("type") == "plan_run"]
    if not starts:
        starts = [run["started_at"] for task in tasks.values() for run in task["runs"]
                  if run.get("started_at") is not None]
        anchor = min(starts) if starts else None
    else:
        anchor = min(starts)
    start = anchor - 300 if anchor is not None else None
    for task in tasks.values():
        task["runs"] = [run for run in task["runs"] if run.get("started_at") is not None
                        and start is not None and run["started_at"] >= start]
    try:
        events = read_plan_events(project, plan_name, list(tasks), since=start, until=None) if start is not None else []
    except Exception:
        events = []
    times = [event["t"] for event in events]
    times += [run["completed_at"] for task in tasks.values() for run in task["runs"]
              if run.get("completed_at") is not None]
    running = any(task["status"] in {"in_progress", "running"} for task in tasks.values())
    running |= any(task["runs"]
                   and task["runs"][-1].get("status") in {"in_progress", "running"}
                   and task["runs"][-1].get("completed_at") is None
                   for task in tasks.values())
    end = max(times, default=None) if not running else None
    if start is not None and end is not None:
        try:
            events = read_plan_events(project, plan_name, list(tasks), since=start, until=end)
        except Exception:
            events = []
    try:
        siblings = sibling_plans(project, plan_name, intent_ref)
    except Exception:
        siblings = {"intent_known": False, "siblings": []}
    return {"start": start, "end": end}, events, siblings


def build_plan_detail(project_path: str | Path, plan_name: str, now_reader=None) -> dict | None:
    """Return available plan details, or None if the plan cannot be read safely."""
    try:
        return _build_plan_detail(project_path, plan_name, now_reader=now_reader)
    except Exception:
        return None
