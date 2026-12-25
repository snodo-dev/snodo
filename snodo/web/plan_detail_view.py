"""Dashboard plan detail view with its live now block."""

from __future__ import annotations

from pathlib import Path

from snodo.infrastructure.plan_detail import build_plan_detail as _build_plan_detail


def build_plan_detail(project_path: str | Path, plan_name: str) -> dict | None:
    """Return plan details with the dashboard-only live block."""
    try:
        from snodo.web import plan_now

        now_reader = plan_now.running_now
    except Exception:
        now_reader = None
    return _build_plan_detail(project_path, plan_name, now_reader=now_reader)
