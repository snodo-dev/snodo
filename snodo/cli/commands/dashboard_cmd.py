"""Dashboard command - Launch the terminal or local web dashboard."""

import sys
from pathlib import Path
from types import SimpleNamespace

import typer

from snodo.infrastructure.paths import resolve_project_root


def register(app: typer.Typer) -> None:
    """Register top-level commands onto the CLI app."""

    @app.command()
    def dashboard(
        web: bool = typer.Option(False, "--web/--cli", help="Show the local web dashboard (default: terminal)"),
        port: int | None = typer.Option(None, "--port", help="Web only: listen on this port (default: first free from 44331)"),
        root: list[Path] | None = typer.Option(None, "--root", help="Web only: scan this folder for projects; save roots for later"),
        json_output: bool = typer.Option(False, "--json", help="Print one snapshot for the current project; no web options"),
        projects: str | None = typer.Option(None, "--projects", help="Exact project folders, comma-separated; terminal or web"),
    ) -> None:
        """Show the terminal dashboard by default, the local web dashboard with --web,
        or one JSON snapshot with --json.

        The terminal dashboard uses the current project; press p to switch between
        projects named with --projects. The web dashboard uses saved scan roots
        unless --root or --projects is given. --root scans up to three levels deep
        and replaces saved roots. --projects names exact directories (comma-separated,
        with ~ expanded); each must contain .snodo/. --projects is not saved, works
        in terminal and web modes, and cannot be combined with --root or --json.
        --port and --root apply only to --web. --json always uses the current project.

        Examples:
          snodo dashboard
          snodo dashboard --web --port 8123
          snodo dashboard --web --root ~/work
          snodo dashboard --projects ~/work/one,~/work/two
          snodo dashboard --json
        """
        if projects is not None and root:
            typer.echo("Error: --projects cannot be combined with --root.", err=True)
            raise typer.Exit(1)

        if json_output and (web or port is not None or root or projects is not None):
            typer.echo("Error: --json cannot be combined with --web, --port, --root, or --projects.", err=True)
            raise typer.Exit(1)

        if json_output:
            from snodo.cli.json_output import emit_json
            from snodo.dashboard.snapshot import build_snapshot

            project_root = resolve_project_root(start=str(Path.cwd())) or str(Path.cwd())
            raise typer.Exit(emit_json(build_snapshot(project_root)))

        if web:
            from snodo.web.projects import resolve_explicit_projects, resolve_projects, split_project_paths
            from snodo.web.roots import load_roots, save_roots
            from snodo.web.app import serve

            if projects is not None:
                try:
                    selected_projects = resolve_explicit_projects(split_project_paths(projects), Path.cwd())
                except ValueError as exc:
                    typer.echo(f"Error: {exc}", err=True)
                    raise typer.Exit(1) from exc
            else:
                roots = root if root else load_roots()
                if root:
                    save_roots(root)
                selected_projects = resolve_projects(roots, Path.cwd())
            if not selected_projects and (root or projects is not None):
                typer.echo(
                    "Error: No Snodo projects found; pass --root or run this command inside a snodo project.",
                    err=True,
                )
                raise typer.Exit(1)
            serve(selected_projects, port)
            return

        if port is not None or root:
            typer.echo("Error: --port and --root are only valid with --web.", err=True)
            raise typer.Exit(1)
        explicit_roots = None
        if projects is not None:
            from snodo.web.projects import resolve_explicit_projects, split_project_paths
            try:
                explicit_roots = [str(project.path) for project in resolve_explicit_projects(split_project_paths(projects), Path.cwd())]
            except ValueError as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(1) from exc
        return dashboard_command(SimpleNamespace(project_roots=explicit_roots) if explicit_roots else SimpleNamespace())


def snop_entry():
    """Entry point for the 'snop' shortcut command."""
    from types import SimpleNamespace
    args = SimpleNamespace()
    sys.exit(dashboard_command(args))


def dashboard_command(args) -> int:
    """Launch the Snodo TUI dashboard."""
    project_root = resolve_project_root(start=str(Path.cwd())) or str(Path.cwd())

    project_roots = getattr(args, "project_roots", None)
    if project_roots:
        project_root = project_roots[0]
    # Verify .snodo/ exists
    snodo_dir = Path(project_root) / ".snodo"
    if not snodo_dir.is_dir():
        print("Error: Not a snodo project (no .snodo/ directory)", file=sys.stderr)
        print("Run 'snodo init' first.", file=sys.stderr)
        return 1

    try:
        from snodo.dashboard.app import run_dashboard
        if project_roots:
            run_dashboard(project_root=project_root, project_roots=project_roots)
        else:
            run_dashboard(project_root=project_root)
        return 0
    except ImportError as e:
        print(f"Error: Dashboard requires 'textual' package: {e}", file=sys.stderr)
        print("Install with: pip install textual", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Error: Dashboard failed: {e}", file=sys.stderr)
        return 1
