"""MCP handlers for discovering and running protocol integrations."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class IntegrationToolHandler:
    """Expose the shared integration overview and operation dispatcher."""

    def __init__(self, project_root: str):
        self.project_root = Path(project_root)

    @staticmethod
    def _error(message: str) -> None:
        from snodo.mcp.server import MCPError

        raise MCPError(message)

    def handle_integration_list(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from snodo.mcp.integrations_overview import integrations_overview

        overview = integrations_overview(self.project_root)
        selectors = arguments.get("targets")
        if selectors is not None:
            if not isinstance(selectors, list) or any(not isinstance(item, str) for item in selectors):
                self._error("targets must be a list of target selectors")
            overview["targets"] = [
                target for target in overview["targets"]
                if any(
                    selector == target["plugin"]
                    or selector == f"{target['plugin']}:{target['name']}"
                    for selector in selectors
                )
            ]
        return overview

    def handle_integration_run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from snodo.integrations.contracts import get_operation

        category = arguments.get("category")
        operation = arguments.get("operation")
        if not isinstance(category, str) or not isinstance(operation, str):
            self._error("integration_run requires string category and operation")
        try:
            get_operation(category, operation)
        except ValueError as exc:
            self._error(str(exc))
        targets = arguments.get("targets")
        if targets is not None and (
            not isinstance(targets, list) or any(not isinstance(item, str) for item in targets)
        ):
            self._error("targets must be a list of target selectors")
        payload = arguments.get("arguments", {})
        if not isinstance(payload, dict):
            self._error("arguments must be an object")

        if category == "intent_sources" and operation == "pull":
            unknown = sorted(set(payload) - {"dry_run", "limit"})
            if unknown:
                self._error(
                    "intent_sources pull does not accept arguments: "
                    + ", ".join(unknown)
                )
            dry_run = payload.get("dry_run", False)
            limit = payload.get("limit", 50)
            if not isinstance(dry_run, bool):
                self._error("arguments.dry_run must be a boolean")
            if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
                self._error("arguments.limit must be an integer from 1 to 100")
            from snodo.mcp.intent_pull import pull_intents

            return pull_intents(self.project_root, targets=targets, dry_run=dry_run, limit=limit)

        selectors = [None] if targets is None else targets
        results = []
        for selector in selectors:
            if category == "trackers" and operation == "sync":
                plan = payload.get("plan")
                dry_run = payload.get("dry_run", False)
                if not isinstance(plan, str) or not plan:
                    self._error("trackers sync requires arguments.plan")
                if not isinstance(dry_run, bool):
                    self._error("arguments.dry_run must be a boolean")
                from snodo.mcp.tracker_sync import sync_trackers

                result = sync_trackers(self.project_root, plan, dry_run=dry_run, selector=selector)
            else:
                # Contract validation above means this is a declared operation
                # without an MCP implementation.
                self._error(
                    f"No MCP implementation for {category}.{operation}; "
                    "implemented operations: trackers.sync, intent_sources.pull."
                )
            results.extend(result["results"])
        return {"ok": all(item["ok"] for item in results), "results": results}

    def tool_handlers(self) -> dict[str, Any]:
        return {
            "integration_list": self.handle_integration_list,
            "integration_run": self.handle_integration_run,
        }
