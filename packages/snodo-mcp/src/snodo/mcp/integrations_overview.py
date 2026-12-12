"""Read-only overview of integration contracts, plugins, and project targets."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def integrations_overview(project_root: str | Path = ".") -> dict[str, Any]:
    """Return integration definitions, tracker plugin status, and safe target data.

    Settings are represented by their keys only; values may contain credentials.
    """
    from snodo.infrastructure.integration_targets import load_integration_targets
    from snodo.integrations.contracts import categories
    from snodo.trackers.registry import _default_registry as registry

    definitions = categories()
    targets: list[dict[str, Any]] = []
    for category in definitions:
        if category.name != "trackers":
            continue
        for target in load_integration_targets(project_root, category.name):
            targets.append(
                {
                    "plugin": target["plugin"],
                    "name": target["name"],
                    "enabled": target["enabled"],
                    "settings_keys": sorted(target.get("settings", {}).keys() - {"tracker", "tracker_identity"}),
                }
            )

    status = registry.plugin_status()
    operations = registry.plugin_operations()
    used_plugins = {target["plugin"] for target in targets}
    plugins = []
    for name in sorted(status):
        entry = status[name]
        plugins.append(
            {
                "name": name,
                "status": entry["status"],
                "operations": sorted(operations.get(name, ())),
                "error": entry.get("error", ""),
            }
        )

    installed = {plugin["name"] for plugin in plugins if plugin["status"] == "installed"}
    problems = []
    for target in targets:
        plugin = next((item for item in plugins if item["name"] == target["plugin"]), None)
        if plugin is None:
            problems.append({"type": "missing_plugin", "plugin": target["plugin"], "target": target["name"]})
        elif plugin["status"] == "failed":
            problems.append({"type": "failed_plugin", "plugin": target["plugin"], "target": target["name"], "error": plugin["error"]})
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
