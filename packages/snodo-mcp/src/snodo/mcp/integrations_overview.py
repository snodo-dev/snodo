"""Read-only overview of integration contracts, plugins, and project targets."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def integrations_overview(project_root: str | Path = ".") -> dict[str, Any]:
    """Return integration definitions, plugin status, and safe target data.

    Each declared category is inspected through its own plugin registry.
    Settings are represented by their keys only; values may contain credentials.
    """
    from snodo.infrastructure.integration_targets import load_integration_targets
    from snodo.integrations.contracts import categories
    from snodo.intent_sources.registry import _default_registry as intent_source_registry
    from snodo.trackers.registry import _default_registry as tracker_registry

    registries = {
        "trackers": tracker_registry,
        "intent_sources": intent_source_registry,
    }
    definitions = categories()
    targets: list[dict[str, Any]] = []
    plugins: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []

    for category in definitions:
        registry = registries[category.name]
        hidden_keys = {"tracker", "tracker_identity"} if category.name == "trackers" else set()
        category_targets: list[dict[str, Any]] = []
        for target in load_integration_targets(project_root, category.name):
            entry = {
                "plugin": target["plugin"],
                "name": target["name"],
                "enabled": target["enabled"],
                "settings_keys": sorted(target.get("settings", {}).keys() - hidden_keys),
            }
            category_targets.append(entry)
            targets.append(entry)

        status = registry.plugin_status()
        operations = registry.plugin_operations()
        category_plugins: list[dict[str, Any]] = []
        for name in sorted(status):
            entry = status[name]
            plugin = {
                "name": name,
                "status": entry["status"],
                "operations": sorted(operations.get(name, ())),
                "error": entry.get("error", ""),
            }
            category_plugins.append(plugin)
            plugins.append(plugin)

        used_plugins = {target["plugin"] for target in category_targets}
        installed = {
            plugin["name"] for plugin in category_plugins if plugin["status"] == "installed"
        }
        for target in category_targets:
            plugin = next(
                (item for item in category_plugins if item["name"] == target["plugin"]),
                None,
            )
            if plugin is None:
                problems.append(
                    {
                        "type": "missing_plugin",
                        "plugin": target["plugin"],
                        "target": target["name"],
                    }
                )
            elif plugin["status"] == "failed":
                problems.append(
                    {
                        "type": "failed_plugin",
                        "plugin": target["plugin"],
                        "target": target["name"],
                        "error": plugin["error"],
                    }
                )
        for name in sorted(installed - used_plugins):
            problems.append({"type": "unused_plugin", "plugin": name, "informational": True})

    return {
        "categories": [
            {
                "name": category.name,
                "operations": [
                    {
                        "name": operation.name,
                        "intended_use": operation.description,
                        "arguments_schema": operation.arguments_schema,
                        "result_schema": operation.result_schema,
                    }
                    for operation in category.operations
                ],
            }
            for category in definitions
        ],
        "plugins": plugins,
        "targets": targets,
        "problems": problems,
    }
