"""Pull open items from configured intent sources into local intent records."""

from __future__ import annotations

import typer


def _failure_message(message: str) -> str:
    markers = (
        "No intent source integration targets are configured",
        "No enabled intent_sources",
        "Unknown integration target selector",
        "No intent source integration targets could run",
    )
    if any(marker in message for marker in markers):
        message += (
            " Configure an intent_sources target in this project's integrations file"
            " (`integrations.yml`) and install its plugin with `snodo plugin install <name>`."
        )
    return message


def _emit_error(message: str, json_output: bool) -> None:
    from snodo.cli.json_output import emit_json, schema_name

    if json_output:
        emit_json({"schema": schema_name("intent.pull"), "ok": False, "error": message}, 1)
        raise typer.Exit(1)
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)


def _echo_target(entry: dict, store) -> None:
    identity = entry.get("identity") or f"{entry.get('plugin', 'unknown')}:{entry.get('name', 'default')}"
    target_result = entry.get("result") or {}
    typer.echo(
        f"{identity}: {target_result.get('recorded', 0)} recorded, "
        f"{target_result.get('superseded', 0)} superseded, "
        f"{target_result.get('unchanged', 0)} unchanged, "
        f"{target_result.get('failed', 0)} failed"
    )
    for intent_id in target_result.get("intent_ids", []):
        try:
            text = store.get(intent_id).get("text", "")
            first_line = text.splitlines()[0] if text else ""
        except Exception:
            first_line = ""
        typer.echo(f"  {intent_id}: {first_line}")
    failures = target_result.get("failures", [])
    if not failures and not entry.get("ok") and entry.get("error"):
        failures = [entry["error"]]
    for failure in failures:
        typer.echo(f"  {failure}")


def pull(
    source: list[str] | None = typer.Option(
        None, "--source", help="Intent source plugin or plugin:name (repeatable)"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report what would change without recording intents"
    ),
    limit: int = typer.Option(
        50, "--limit", min=1, max=100, help="Maximum open items to fetch per target"
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
):
    """Pull open items from configured intent sources."""
    from snodo.cli.json_output import emit_json, schema_name
    from snodo.infrastructure.intent_store import IntentStore
    from snodo.mcp.intent_pull import pull_intents

    from snodo.infrastructure.paths import require_project_root

    try:
        root = require_project_root()
    except SystemExit as exc:
        _emit_error(str(exc).removeprefix("Error: "), json_output)

    try:
        result = pull_intents(
            root, targets=source or None, dry_run=dry_run, limit=limit
        )
    except Exception as exc:
        _emit_error(_failure_message(str(exc)), json_output)

    results = result.get("results", [])
    if not results:
        _emit_error(
            _failure_message("No intent source integration targets could run."),
            json_output,
        )

    ok = bool(result.get("ok"))
    payload = {
        "schema": schema_name("intent.pull"),
        "ok": ok,
        "dry_run": dry_run,
        "results": results,
    }
    if json_output:
        emit_json(payload, 0 if ok else 1)
        if not ok:
            raise typer.Exit(1)
        return 0

    store = IntentStore(root)
    for entry in results:
        _echo_target(entry, store)
    if dry_run:
        typer.echo("Dry run: nothing was written.")
    typer.echo("Intent pull: " + ("ok" if ok else "failed"))
    if not ok:
        raise typer.Exit(1)
    return 0
