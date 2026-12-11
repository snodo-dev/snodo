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


def _catalogue_entry(name):
    from snodo.tools.plugin_catalogue import get_plugin, get_plugin_by_distribution

    return get_plugin(name) or get_plugin_by_distribution(name)


def _installer_command(distribution, *, uninstall=False):
    from snodo.tools.plugin_installer import (
        build_install_args, build_uninstall_args, detect_install_environment,
    )

    environment = detect_install_environment()
    builder = build_uninstall_args if uninstall else build_install_args
    return builder(distribution, environment)


def _display_command(args):
    import shlex
    return shlex.join(args)


@app.command("install")
def plugins_install(
    name: str | None = typer.Argument(None, help="Catalogue plugin name or distribution"),
    package: str | None = typer.Option(None, "--package", help="Install an uncatalogued distribution"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip third-party package confirmation"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the command without running it"),
):
    """Install a catalogued plugin or explicitly approved third-party package."""
    from snodo.tools.plugin_installer import run_installer, validate_distribution_name
    from snodo.tools.plugin_catalogue import get_plugin_by_distribution

    entry = _catalogue_entry(name) if name else None
    if package is not None:
        if name is not None:
            typer.echo("Do not combine a plugin name with --package.", err=True)
            raise typer.Exit(2)
        try:
            distribution = validate_distribution_name(package)
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from None
        entry = get_plugin_by_distribution(distribution)
        if entry is not None:
            typer.echo("This package is catalogued; install it by its plugin name.", err=True)
            raise typer.Exit(2)
    else:
        if entry is None:
            typer.echo("Unknown plugin. Use --package <distribution> to install third-party code.", err=True)
            raise typer.Exit(2)
        if entry.bundled:
            typer.echo(f"{entry.name} is already included with Snodo.")
            return
        distribution = entry.distribution

    try:
        args = _installer_command(distribution)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    command = _display_command(args)
    typer.echo(f"Command: {command}")
    if package is not None and not yes:
        if not typer.confirm("This runs third-party code. Continue?", default=False):
            raise typer.Exit(1)
    if dry_run:
        return
    code, output = (run_installer(args, runner=_runner) if _runner is not None else run_installer(args))
    if code:
        typer.echo(f"Install failed: {command}", err=True)
        if output:
            typer.echo(output, err=True)
        raise typer.Exit(code or 1)
    if entry is None:
        typer.echo(f"Installed {distribution}.")
        return
    from snodo.mcp.plugin_status import extension_plugin_status
    status = extension_plugin_status().get(entry.entry_point_group, {}).get(entry.name, {})
    if status.get("status") == "installed":
        typer.echo(f"{entry.name} installed and loaded.")
    else:
        typer.echo(f"{entry.name} installed, but did not load: {status.get('error', 'plugin not found')}", err=True)
        raise typer.Exit(1)


@app.command("uninstall")
def plugins_uninstall(name: str = typer.Argument(..., help="Catalogue plugin name or distribution")):
    """Uninstall a catalogued plugin."""
    from snodo.tools.plugin_installer import run_installer

    entry = _catalogue_entry(name)
    if entry is None:
        typer.echo("Only catalogued plugins can be uninstalled.", err=True)
        raise typer.Exit(2)
    if entry.bundled:
        typer.echo(f"{entry.name} is bundled with Snodo and cannot be uninstalled.")
        raise typer.Exit(1)
    args = _installer_command(entry.distribution, uninstall=True)
    command = _display_command(args)
    typer.echo(f"Command: {command}")
    code, output = (run_installer(args, runner=_runner) if _runner is not None else run_installer(args))
    if code:
        typer.echo(f"Uninstall failed: {command}", err=True)
        if output:
            typer.echo(output, err=True)
        raise typer.Exit(code or 1)
    typer.echo(f"Uninstalled {entry.name}.")


_runner = None
