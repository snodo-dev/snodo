"""Entry point for the Now-first terminal dashboard."""

from typing import Optional


def run_dashboard(project_root: Optional[str] = None):
    """Run the Snodo TUI dashboard.

    Args:
        project_root: Project root directory (defaults to cwd).
    """
    from snodo.dashboard.now_app import NowApp

    app = NowApp(project_root=project_root)
    app.run()
