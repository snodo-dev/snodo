"""Shared tracker synchronization for CLI and MCP callers."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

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
            "No tracker integration targets are configured in the protocol."
        )

    # Load before dispatch so a missing/invalid plan is a whole-call error.
    loaded = PlannerMCP(str(root)).get_plan(plan_name)
    plan_data = {
        "name": loaded.name,
        "intent": loaded.intent,
        "waves": [wave.model_dump() for wave in loaded.waves],
        "statuses": {key: task.status for key, task in loaded.tasks.items()},
    }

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
