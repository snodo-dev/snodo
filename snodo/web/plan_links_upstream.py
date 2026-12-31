"""Read the message and remote plan that preceded a plan."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import yaml

from snodo.infrastructure.intent_store import IntentStore
from snodo.infrastructure.orchestrator_mailbox import get_message
from snodo.infrastructure.plan_files import _inside, _plan_dir
from snodo.infrastructure.plan_yaml import read_plan_yaml
from snodo.web.projects import Project
from snodo.web.task_spec import _safe_name


def _read_plan(directory):
    try:
        path = _inside(directory / "plan.yml", directory)
        if path is None or not path.is_file():
            return {}
        return read_plan_yaml(path)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError, RuntimeError):
        return {}


def upstream_links(projects: Iterable[Project], project_path: str | Path, plan_name: str) -> list[dict]:
    """Return the originating message's public metadata, without changing stores."""
    try:
        if not _safe_name(plan_name):
            return []
        project = Path(project_path).resolve()
        directory = _plan_dir(project, plan_name)
        if directory is None:
            return []
        intent_id = _read_plan(directory).get("intent_ref")
        if not isinstance(intent_id, str):
            return []
        store = IntentStore(project)
        root = (project / ".snodo" / "intents").resolve(strict=True)
        intent_file = (store.directory / intent_id / "intent.json").resolve(strict=True)
        if not root.is_relative_to((project / ".snodo").resolve()) or not intent_file.is_relative_to(root):
            return []
        source = store.get(intent_id).get("from_message")
        if not isinstance(source, dict) or not isinstance(source.get("message_id"), str):
            return []
        message = get_message(project, source["message_id"])
        if not isinstance(message, dict):
            return []
        metadata = message.get("metadata")
        if not isinstance(metadata, dict) or not isinstance(metadata.get("from"), dict):
            return []
        sender_path = metadata["from"].get("project")
        if not isinstance(sender_path, str) or not Path(sender_path).is_absolute() or not Path(sender_path).name:
            return []
        sender = Path(sender_path).resolve()
        registered = next((item for item in projects if Path(item.path).resolve() == sender), None)
        name = Path(registered.name).name if registered else sender.name
        reference = metadata.get("plan")
        if not isinstance(reference, dict) or not isinstance(reference.get("plan"), str):
            reference = {}
        remote_plan = reference.get("plan")
        linked = None
        if registered and _safe_name(remote_plan) and _plan_dir(sender, remote_plan):
            linked = {"project": name, "plan": remote_plan}
        return [{"message_id": source["message_id"], "sent_at": metadata.get("sentAt"),
                 "from_project": name, "from_orchestrator": source.get("from_orchestrator"),
                 "plan": remote_plan, "task": reference.get("task"), "linked_plan": linked}]
    except Exception:
        return []
