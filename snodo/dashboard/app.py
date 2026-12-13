"""Entry point for the Now-first terminal dashboard."""

from typing import Optional


def run_dashboard(project_root: Optional[str] = None, project_roots: Optional[list[str]] = None):
    """Run the Snodo TUI dashboard for one or more project roots.

    Args:
        project_root: Project root directory (defaults to cwd).
        project_roots: Optional ordered project roots; the first is active.
    """
    from snodo.dashboard.now_app import NowApp

    if project_roots is None:
        app = NowApp(project_root=project_root)
    else:
        app = NowApp(project_root=project_root, project_roots=project_roots)
    app.run()
