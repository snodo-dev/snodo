"""Find messages sent by a plan and the live plans they started."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from snodo.infrastructure.intent_store import IntentStore
from snodo.infrastructure.intent_trace import plans_for_intent
from snodo.infrastructure.orchestrator_mailbox import read_messages
from snodo.web.mail import _time
from snodo.web.task_spec import _safe_name


def downstream_links(projects: Iterable[Any], project_path: str | Path, plan_name: str) -> list[dict]:
    """Return up to 50 outgoing messages, oldest first, without changing stores."""
    if not _safe_name(plan_name):
        return []
    source = str(Path(project_path).resolve())
    result = []
    seen = set()
    for project in projects:
        try:
            path = str(Path(project.path).resolve())
            if path == source or path in seen:
                continue
            seen.add(path)
            messages = read_messages(path, include_read=True, limit=200, mark_read=False)
        except Exception:
            continue

        matches = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            metadata = message.get("metadata")
            if not isinstance(metadata, dict):
                continue
            sender, reference = metadata.get("from"), metadata.get("plan")
            if not isinstance(sender, dict) or not isinstance(reference, dict):
                continue
            if sender.get("project") != source or reference.get("plan") != plan_name:
                continue
            if not isinstance(message.get("messageId"), str):
                continue
            matches.append({"message_id": message["messageId"], "sent_at": metadata.get("sentAt"),
                            "to_project": project.name, "task": reference.get("task"), "plans": []})

        if matches:
            by_id = {entry["message_id"]: entry for entry in matches}
            try:
                intents = IntentStore(path).list()
            except Exception:
                intents = []
            for intent in intents:
                origin = intent.get("from_message")
                if not isinstance(origin, dict) or origin.get("message_id") not in by_id:
                    continue
                try:
                    plans = plans_for_intent(path, intent["id"])
                    by_id[origin["message_id"]]["plans"].extend(
                        {"project": project.name, "plan": plan["name"]} for plan in plans
                    )
                except Exception:
                    continue
        result.extend(matches)
    result.sort(key=lambda entry: _time(entry["sent_at"]))
    return result[:50]
