"""Read-only overview of integration contracts and project configuration."""

import typer

COMMAND_NAME = "integrations"
app = typer.Typer(invoke_without_command=True, help="Inspect integrations")


@app.callback()
def _callback(ctx: typer.Context):
    if ctx.invoked_subcommand is None:
        print(ctx.get_help())


@app.command("list")
def integrations_list(
    json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
):
    """List integration categories, plugins, and configured targets."""
    from snodo.cli.json_output import EXIT_PASS, emit_json
    from snodo.infrastructure.paths import resolve_project_root
    from snodo.mcp.integrations_overview import integrations_overview

    project_root = resolve_project_root()
    if project_root is None:
        if json:
            from snodo.cli.json_output import emit_error

            return emit_error("integrations", "Not inside a Snodo project")
        raise typer.BadParameter("Not inside a Snodo project")

    overview = integrations_overview(project_root)
    if json:
        return emit_json({"schema": "snodo.integrations.v1", "ok": True, **overview}, EXIT_PASS)

    print("Categories:")
    for category in overview["categories"]:
        print(f"  {category['name']}:")
        for operation in category["operations"]:
            print(f"    {operation['name']}: {operation['intended_use']}")
    print("Installed plugins:")
    if not overview["plugins"]:
        print("  (none)")
    for plugin in overview["plugins"]:
        details = ", ".join(plugin["operations"]) or "no declared operations"
        print(f"  {plugin['name']}: {plugin['status']} ({details})")
    print("Configured targets:")
    if not overview["targets"]:
        print("  (none)")
    for target in overview["targets"]:
        print(f"  {target['name']} ({target['plugin']})" + (" [disabled]" if not target["enabled"] else ""))
        for problem in overview["problems"]:
            if problem.get("target") == target["name"] and problem["type"] in {"missing_plugin", "failed_plugin"}:
                print(f"    Warning: plugin {target['plugin']} is {problem['type'].replace('_', ' ')}")
    return EXIT_PASS
