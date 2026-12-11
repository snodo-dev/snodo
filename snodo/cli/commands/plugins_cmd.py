"""Read-only inventory of Snodo entry-point plugins."""

import importlib.metadata

import typer

COMMAND_NAME = "plugins"
app = typer.Typer(invoke_without_command=True, help="Inspect Snodo plugins")


@app.callback()
def _plugins_callback(ctx: typer.Context):
    if ctx.invoked_subcommand is None:
        print(ctx.get_help())


def _inventory(group_filter=None):
    from snodo.mcp.plugin_status import extension_plugin_status
    from snodo.tools.plugin_catalogue import list_plugins

    raw = extension_plugin_status()
    groups = {}
    loaded = set()
    for group, entries in raw.items():
        if group_filter and group != group_filter:
            continue
        plugins = []
        for name, record in sorted(entries.items()):
            status = record.get("status", "failed")
            item = {"name": name, "status": status}
            if status == "failed":
                item["error"] = record.get("error", "Unknown load error")
            distribution = next(
                (dist for dist in importlib.metadata.distributions()
                 if any(ep.group == group and ep.name == name for ep in dist.entry_points)),
                None,
            )
            item["distribution"] = (
                distribution.metadata.get("Name") if distribution else None
            )
            item["version"] = distribution.version if distribution else None
            plugins.append(item)
            if status == "installed":
                loaded.add((group, name))
        groups[group] = plugins

    not_installed = []
    for plugin in list_plugins():
        group = plugin.entry_point_group
        if group_filter and group != group_filter:
            continue
        if (group, plugin.name) in loaded:
            continue
        not_installed.append({
            "name": plugin.name,
            "distribution": plugin.distribution,
            "group": group,
            "description": plugin.description,
            "bundled": plugin.bundled,
            "install_command": f"snodo plugins install {plugin.name}",
        })
    return groups, not_installed


@app.command("list")
def plugins_list(
    json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
    group: str | None = typer.Option(None, "--group", help="Filter by entry-point group"),
):
    """List loaded plugins and optional catalogue entries."""
    from snodo.cli.json_output import EXIT_PASS, emit_json

    groups, not_installed = _inventory(group)
    if json:
        return emit_json({"schema": "snodo.plugins.v1", "ok": True,
                          "groups": groups, "not_installed": not_installed}, EXIT_PASS)
    for group_name, plugins in groups.items():
        print(f"{group_name}:")
        if not plugins:
            print("  (none)")
        for plugin in plugins:
            suffix = f" ({plugin['distribution']} {plugin['version']})" if plugin.get("version") else ""
            if plugin["status"] == "failed":
                print(f"  {plugin['name']}: failed: {plugin.get('error', 'Unknown load error')}{suffix}")
            else:
                print(f"  {plugin['name']}: installed{suffix}")
    print("Not installed:")
    if not not_installed:
        print("  (none)")
    for plugin in not_installed:
        print(f"  {plugin['name']} ({plugin['distribution']}): {plugin['description']}")
        print(f"    Install: {plugin['install_command']}")
    return EXIT_PASS
