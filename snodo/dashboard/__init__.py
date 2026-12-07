"""Snodo TUI Dashboard - Real-time observability."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from snodo.dashboard.app import SnodoDashboard

__all__ = ["SnodoDashboard"]


def __getattr__(name: str):
    if name == "SnodoDashboard":
        from snodo.dashboard.app import SnodoDashboard
        return SnodoDashboard
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
