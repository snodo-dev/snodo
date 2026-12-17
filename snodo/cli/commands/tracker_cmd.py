"""Synchronize a plan with configured issue-tracker targets."""

from __future__ import annotations

from pathlib import Path

import typer

COMMAND_NAME = "tracker"
app = typer.Typer(help="Synchronize plans with issue trackers")


def _project_root() -> Path:
    for candidate in (Path.cwd(), *Path.cwd().parents):
        if (candidate / ".snodo" / "protocol.yml").is_file():
            return candidate.resolve()
    return Path.cwd().resolve()


@app.command("sync")
def sync_plan(
    plan: str = typer.Argument(..., help="Plan name"),
    tracker: str | None = typer.Option(None, "--tracker", help="Tracker plugin or plugin:name"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report changes without writing mappings"),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
):
    """Create or update tracker items for a plan."""
    from snodo.cli.json_output import emit_json
    from snodo.mcp.tracker_sync import sync_trackers

    try:
        result = sync_trackers(_project_root(), plan, dry_run=dry_run, selector=tracker)
    except Exception as exc:
        message = str(exc)
        if "No tracker integration targets are configured" in message or "No enabled trackers integration targets" in message:
            message += " Enable a target in the protocol's integrations section (the protocol section) or in this project's entries in the integrations file (`integrations.yml`) in the snodo home, and install its plugin with `snodo plugin install <name>`."
        return _error(message, json_output, plan=plan)

    payload = {"schema": "snodo.tracker_sync.v2", "ok": bool(result.get("ok")), "plan": plan, "dry_run": dry_run, "results": result.get("results", [])}
    if json_output:
        return emit_json(payload, 0 if payload["ok"] else 1)

    for entry in payload["results"]:
        identity = entry.get("identity", f"{entry.get('plugin', 'unknown')}:{entry.get('name', 'default')}")
        typer.echo(f"{identity}:")
        target_result = entry.get("result") or {}
        typer.echo(f"  {target_result.get('created', 0)} created, {target_result.get('updated', 0)} updated, {target_result.get('unchanged', 0)} unchanged, {target_result.get('failed', 0)} failed")
        for failure in target_result.get("failures", []):
            typer.echo(f"  {failure['item']}: {failure['error']}")
        if target_result.get("epic_url"):
            typer.echo(f"  Epic: {target_result['epic_url']}")
        if not entry.get("ok"):
            typer.echo(f"  Error: {entry.get('error', 'target failed')}")
    typer.echo("Tracker sync: " + ("ok" if payload["ok"] else "failed"))
    if not payload["ok"]:
        raise typer.Exit(1)
    return 0


def _error(message: str, json_output: bool, **fields):
    from snodo.cli.json_output import emit_json

    if json_output:
        return emit_json({"schema": "snodo.tracker_sync.v2", "ok": False, "error": message, **fields}, 1)
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)
