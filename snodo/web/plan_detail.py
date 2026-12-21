"""Build a read-only detail view of a live or archived plan."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from snodo.compiler.models import Plan
from snodo.infrastructure.intent_store import IntentStore
from snodo.tools.git import open_repo
from snodo.web.delivery import NO_BRANCH, _existing_refs, _merged_refs, _status_for_branch
from snodo.web.task_spec import _safe_name


def _read_file(directory: Path, name: str, loader):
    try:
        path = (directory / name).resolve(strict=True)
        if not path.is_relative_to(directory) or not path.is_file():
            return {}
        data = loader(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeError, ValueError, yaml.YAMLError, RuntimeError):
        return {}


def _plan_dir(project: Path, name: str) -> Path | None:
    for folder in ("plans", "plans-archive"):
        root = project / ".snodo" / folder
        try:
            # Do not allow the plans root or an individual plan to escape the project.
            resolved_root = root.resolve(strict=True)
            if not resolved_root.is_relative_to((project / ".snodo").resolve()):
                continue
            plan = (root / name).resolve(strict=True)
            if plan.is_relative_to(resolved_root) and plan.is_dir():
                return plan
        except (OSError, RuntimeError):
            continue
    return None


def build_plan_detail(project_path: str | Path, plan_name: str) -> dict | None:
    """Return the available plan details, or None for an unsafe or absent plan."""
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
                delivery = _status_for_branch(integration["branch"], _existing_refs(repo), _merged_refs(repo))
        except Exception:
            delivery = NO_BRANCH

    intent_text = None
    if plan.intent_ref:
        try:
            store = IntentStore(project)
            intent_root = (project / ".snodo" / "intents").resolve()
            intent_file = (store.directory / plan.intent_ref / "intent.json").resolve(strict=True)
            if intent_root.is_relative_to((project / ".snodo").resolve()) and intent_file.is_relative_to(intent_root):
                intent_text = store.get(plan.intent_ref)["text"]
        except (OSError, UnicodeError, ValueError, RuntimeError):
            pass

    waves = [wave.model_dump() for wave in plan.waves]
    tasks = {}
    for wave in plan.waves:
        for task_id in wave.tasks:
            entry = statuses.get(task_id)
            status = entry.get("status") if isinstance(entry, dict) else entry
            tasks[task_id] = {"status": status if isinstance(status, str) and status else "pending", "wave": wave.id}
    return {
        "name": plan_name, "intent": plan.intent, "intent_ref": plan.intent_ref,
        "intent_text": intent_text, "integration": integration, "delivery": delivery,
        "waves": waves, "tasks": tasks,
    }
