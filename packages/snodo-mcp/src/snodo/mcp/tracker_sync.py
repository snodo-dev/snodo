"""Shared tracker synchronization for CLI and MCP callers."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from snodo.compiler.models import Plan
from snodo.infrastructure.integration_targets import load_integration_targets


class _ReadOnlyMappingStore:
    """Mapping-store adapter that guarantees dry runs cannot write."""

    def get_entry(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def put_entry(self, *_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("dry-run cannot write tracker mappings")


def _redact(message: str, targets: list[dict[str, Any]]) -> str:
    secrets: set[str] = {
        value for value in os.environ.values() if value and len(value) >= 4
    }

    def collect(value: Any) -> None:
        if isinstance(value, Mapping):
            for nested in value.values():
                collect(nested)
        elif isinstance(value, (list, tuple, set)):
            for nested in value:
                collect(nested)
        elif isinstance(value, str) and value:
            secrets.add(value)

    for target in targets:
        collect(target.get("settings", {}))
    for secret in sorted(secrets, key=len, reverse=True):
        message = message.replace(secret, "[REDACTED]")
    return message


_MAX_DESCRIPTION = 30000
_SHORTENED = "\n[Task specification shortened.]"
_SECTION = re.compile(r"^(?:#{1,6}\s*)?[A-Z][A-Z \/&-]*:?[ \t]*$")


def _intent_summary(spec: str) -> str | None:
    lines = spec.splitlines()
    for index, line in enumerate(lines):
        if line.strip().lstrip("#").strip().rstrip(":") == "INTENT":
            paragraph: list[str] = []
            for following in lines[index + 1 :]:
                text = following.strip()
                if not text:
                    if paragraph:
                        break
                    continue
                if _SECTION.fullmatch(text):
                    break
                paragraph.append(text)
            return " ".join(paragraph)[:200] or None
    return None


def build_plan_data(root: Path, plan: Plan) -> dict[str, Any]:
    """Build read-only tracker input from a loaded plan and its task specs."""
    statuses = {key: task.status for key, task in plan.tasks.items()}
    waves = []
    for wave in plan.waves:
        wave_data = wave.model_dump()
        tasks = []
        task_lines = []
        for task_id in wave.tasks:
            title = task_id.replace("_", " ")
            task: dict[str, Any] = {
                "id": task_id,
                "title": title,
                "status": statuses.get(task_id, "pending"),
            }
            path = (
                root
                / ".snodo"
                / "plans"
                / plan.name
                / f"wave_{wave.id}"
                / f"{task_id}_task.md"
            )
            try:
                spec = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                spec = None
            summary = None
            if spec is not None:
                task["description"] = (
                    spec
                    if len(spec) <= _MAX_DESCRIPTION
                    else spec[: _MAX_DESCRIPTION - len(_SHORTENED)] + _SHORTENED
                )
                summary = _intent_summary(spec)
            task_lines.append(f"- {title}: {summary}" if summary else f"- {title}")
            tasks.append(task)
        dependencies = ", ".join(f"Wave {dep}" for dep in wave.depends_on) or "nothing"
        wave_data["description"] = "\n".join(
            [f"Depends on: {dependencies}", "", "Tasks:", *task_lines]
        )
        wave_data["tasks"] = tasks
        waves.append(wave_data)
    return {
        "name": plan.name,
        "intent": plan.intent,
        "waves": waves,
        "statuses": statuses,
    }


def sync_trackers(
    project_root: str | Path,
    plan_name: str,
    dry_run: bool = False,
    selector: str | None = None,
) -> dict[str, Any]:
    """Reconcile one loaded plan with each selected configured tracker target.

    The returned shape is the integration dispatcher's ``{ok, results}``; each
    successful result contains the reconciliation counters, failures and Epic URL.
    """
    from snodo.infrastructure.tracker_mapping import TrackerMappingStore
    from snodo.integrations.dispatch import dispatch_operation
    from snodo.mcp.planner import PlannerMCP
    from snodo.trackers.base import TrackerReference
    from snodo.trackers.reconciler import reconcile_plan
    from snodo.trackers.registry import TrackerRegistry

    root = Path(project_root).resolve()
    targets = load_integration_targets(root, "trackers")
    if not targets:
        raise ValueError(
            "No tracker integration targets are configured in the protocol's integrations section (the protocol section) or in this project's entries in the integrations file (`integrations.yml`) in the snodo home."
        )

    # Load before dispatch so a missing/invalid plan is a whole-call error.
    loaded = PlannerMCP(str(root)).get_plan(plan_name)
    plan_data = build_plan_data(root, loaded)

    registry = TrackerRegistry()
    registry.discover_plugins()
    store = _ReadOnlyMappingStore() if dry_run else TrackerMappingStore(root)

    def perform(target: Mapping[str, Any]) -> dict[str, Any]:
        plugin = str(target["plugin"])
        tracker_class = registry.lookup(plugin)
        settings = dict(target.get("settings", {}))
        settings["tracker"] = plugin
        settings["tracker_identity"] = str(
            target.get("identity", f"{plugin}:{target.get('name', 'default')}")
        )
        tracker = tracker_class(root, settings)
        summary = reconcile_plan(plan_data, tracker, store, dry_run=dry_run)
        epic = tracker.find_item(TrackerReference("plan", loaded.name))
        failures = [
            {"item": item["item"], "error": _redact(item["error"], [dict(target)])}
            for item in summary.failures
        ]
        return {
            "created": summary.created,
            "updated": summary.updated,
            "unchanged": summary.unchanged,
            "failed": summary.failed,
            "failures": failures,
            "epic_url": epic.url if epic else None,
        }

    result = dispatch_operation("trackers", "sync", targets, selector, perform)
    for entry in result["results"]:
        if not entry["ok"]:
            entry["error"] = _redact(entry["error"], targets)
        elif isinstance(entry.get("result"), dict):
            payload = entry["result"]
            for failure in payload.get("failures", []):
                failure["error"] = _redact(failure["error"], targets)
            if payload.get("failed", 0):
                result["ok"] = False
    return result
