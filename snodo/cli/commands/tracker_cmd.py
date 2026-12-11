"""Synchronize a plan with an installed issue-tracker plugin."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import typer
import yaml

from snodo.trackers.registry import TrackerRegistry

COMMAND_NAME = "tracker"
app = typer.Typer(help="Synchronize plans with issue trackers")


class _ReadOnlyMappingStore:
    """Dry-run adapter that never creates a lock or mapping file."""

    def get_entry(self, *_args):
        return None

    def put_entry(self, *_args, **_kwargs):
        raise AssertionError("dry-run cannot write tracker mappings")


def _project_root() -> Path:
    for candidate in (Path.cwd(), *Path.cwd().parents):
        if (candidate / ".snodo" / "protocol.yml").is_file():
            return candidate.resolve()
    return Path.cwd().resolve()


def _redact(message: str, settings: dict[str, Any]) -> str:
    """Remove credential-like configured values and environment secrets."""

    def configured_strings(value):
        if isinstance(value, str) and value:
            yield value
        elif isinstance(value, dict):
            for nested in value.values():
                yield from configured_strings(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                yield from configured_strings(nested)

    secrets = list(configured_strings(settings))
    secrets.extend(value for value in os.environ.values() if value and len(value) >= 4)
    for secret in sorted(set(secrets), key=len, reverse=True):
        message = message.replace(secret, "[REDACTED]")
    return message


@app.command("sync")
def sync_plan(
    plan: str = typer.Argument(..., help="Plan name"),
    tracker: str | None = typer.Option(
        None, "--tracker", help="Installed tracker plugin name"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report changes without writing mappings"
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Emit machine-readable JSON"
    ),
):
    """Create or update tracker items for a plan."""
    from snodo.cli.json_output import emit_json
    from snodo.infrastructure.tracker_mapping import TrackerMappingStore
    from snodo.mcp.planner import PlannerMCP
    from snodo.trackers.base import TrackerReference
    from snodo.trackers.reconciler import reconcile_plan

    root = _project_root()
    registry = TrackerRegistry()
    registry.discover_plugins()
    names = sorted(registry._trackers)
    if tracker is None:
        if not names:
            return _error(
                "No issue-tracker plugins are installed. Install one with 'snodo plugins install <name>'.",
                json_output,
            )
        if len(names) != 1:
            return _error(
                "Several tracker plugins are installed; choose one with --tracker NAME.",
                json_output,
            )
        tracker = names[0]
    try:
        tracker_class = registry.lookup(tracker)
        protocol_path = root / ".snodo" / "protocol.yml"
        protocol_data = yaml.safe_load(protocol_path.read_text(encoding="utf-8")) or {}
        metadata = (
            protocol_data.get("metadata", {}) if isinstance(protocol_data, dict) else {}
        )
        raw_settings = metadata.get(tracker, {}) if isinstance(metadata, dict) else {}
        settings = dict(raw_settings) if isinstance(raw_settings, dict) else {}
        # Never let reconciler's config-serialization fallback persist settings.
        settings["tracker"] = tracker
        settings["tracker_identity"] = f"{tracker}:default"
        instance = tracker_class(root, settings)
        planner = PlannerMCP(str(root))
        loaded = planner.get_plan(plan)
        task_states = {key: task.status for key, task in loaded.tasks.items()}
        plan_data = {
            "name": loaded.name,
            "intent": loaded.intent,
            "waves": [wave.model_dump() for wave in loaded.waves],
            "statuses": task_states,
        }
        store = _ReadOnlyMappingStore() if dry_run else TrackerMappingStore(root)
        result = reconcile_plan(plan_data, instance, store, dry_run=dry_run)
        epic = instance.find_item(TrackerReference("plan", loaded.name))
        failures = [
            {"item": item["item"], "error": _redact(item["error"], settings)}
            for item in result.failures
        ]
        payload = {
            "schema": "snodo.tracker_sync.v1",
            "ok": result.failed == 0,
            "plan": loaded.name,
            "tracker": tracker,
            "dry_run": dry_run,
            "created": result.created,
            "updated": result.updated,
            "unchanged": result.unchanged,
            "failed": result.failed,
            "failures": failures,
            "epic_url": epic.url if epic else None,
        }
    except Exception as exc:
        safe_error = _redact(str(exc), locals().get("settings", {}))
        return _error(safe_error, json_output, plan=plan, tracker=tracker)

    if json_output:
        return emit_json(payload, 1 if result.failed else 0)
    typer.echo(
        f"Tracker sync: {result.created} created, {result.updated} updated, {result.unchanged} unchanged, {result.failed} failed"
    )
    for failure in failures:
        typer.echo(f"  {failure['item']}: {failure['error']}")
    if payload["epic_url"]:
        typer.echo(f"Epic: {payload['epic_url']}")
    if result.failed:
        raise typer.Exit(1)
    return 0


def _error(message: str, json_output: bool, **fields):
    from snodo.cli.json_output import emit_json

    if json_output:
        return emit_json(
            {
                "schema": "snodo.tracker_sync.v1",
                "ok": False,
                "error": message,
                **fields,
            },
            1,
        )
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)
