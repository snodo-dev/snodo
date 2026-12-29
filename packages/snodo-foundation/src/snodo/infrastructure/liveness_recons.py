"""Running recon records and project-level identity for session-less liveness."""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional, TypedDict

from snodo.infrastructure.cloud_sync import CloudSyncState
from snodo.infrastructure.recon_progress import (
    ReconAgentProgress,
    read_recon_progress,
)
from snodo.project import scope_for_project_id

_logger = logging.getLogger(__name__)

_STALE_AFTER_SECONDS = 600.0
_RECON_EVENTS = frozenset({"recon_started", "recon_completed"})


class LivenessRecon(TypedDict):
    """The local identity and progress facts for one running recon."""

    id: str
    query: str
    agent_count: int
    started_at: str | None


class LivenessReconWithAgents(LivenessRecon):
    """A running recon carrying bounded per-agent progress."""

    agents: list[ReconAgentProgress]


def _read_json(path: Path) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        _logger.debug("liveness: %s unreadable: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def _as_iso(value: Any) -> Any:
    """Epoch numbers become ISO strings; anything else passes through."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC).isoformat()
    return value


def _mtime_or_none(path: Path) -> Optional[float]:
    """A record file's mtime, or None when it cannot be read."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _pid_alive(pid: Any) -> Optional[bool]:
    """Best-effort signal-0 probe, matching the dashboard's semantics."""
    if pid is None:
        return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (ValueError, OSError):
        return None
    return True


def collect_recons(recons_dir: Path, now: float) -> list[LivenessReconWithAgents]:
    """Read running recons locally; terminal and stale records are omitted.

    A recon stores the owning process pid when it starts, so a dead process is
    dropped immediately. Older records without a pid use the same inactivity
    window as stale jobs, preventing abandoned state from staying live forever.
    """
    if not recons_dir.is_dir():
        return []
    recons = []
    for entry in sorted(recons_dir.iterdir()):
        if not entry.is_dir():
            continue
        state = _read_json(entry / "state.json")
        if state is None or state.get("status") != "running":
            continue
        pid = state.get("pid") if isinstance(state.get("pid"), int) else None
        if pid is not None and _pid_alive(pid) is False:
            continue
        activity = _mtime_or_none(entry / "state.json")
        if pid is None and (activity is None or now - activity >= _STALE_AFTER_SECONDS):
            continue
        agents = state.get("agents")
        recons.append({
            "id": str(state.get("recon_id") or entry.name),
            "query": str(state.get("query") or "")[:200],
            "agent_count": len(agents) if isinstance(agents, list) else 0,
            "started_at": _as_iso(state.get("created_at")),
            "agents": read_recon_progress(entry),
        })
    return recons


def project_identity(project_root: str) -> tuple[str, str]:
    """Return the established project identity and scope, or empty when absent.

    Uses the same resolver as the audit log, but never accepts the fresh random
    id that resolver mints when a project has no cached identity and no remote.
    """
    root = Path(project_root)
    cached = _read_json(root / ".snodo" / "project.json") or {}
    has_cached = bool(cached.get("project.id") or cached.get("id"))
    if not has_cached and not (root / ".git").exists():
        return "", ""
    try:
        from snodo.project import get_project_id
        project_id, scope = get_project_id(str(root))
    except Exception as exc:  # noqa: BLE001 — identity is opportunistic
        _logger.debug("liveness: no project identity for %s: %s", root, exc)
        return "", ""
    if not project_id or (not has_cached and scope != "remote"):
        return "", ""
    return project_id, scope_for_project_id(project_id)


def event_session_id(
    event_type: str, event: Any, project_root: str, session_id: str,
) -> str:
    """The liveness key for one audit event; recon events work without a session."""
    if session_id:
        return str(session_id)
    if event_type not in _RECON_EVENTS:
        return ""
    project_id = getattr(event, "project_id", "")
    if not isinstance(project_id, str) or not project_id:
        project_id, _ = project_identity(project_root)
    if not project_id:
        return ""
    return CloudSyncState.project_cursor_id(project_id)


def snapshot_identity(
    session_id: str, session: Optional[dict], project_root: str,
) -> tuple[str, str]:
    """Project id and scope for a snapshot; an existing session file wins."""
    if isinstance(session, dict):
        project_id = str(session.get("project_id") or "")
        if not project_id:
            return "", ""
        return project_id, scope_for_project_id(project_id)
    if session_id.startswith("project:"):
        project_id = session_id[len("project:"):]
        if project_id:
            return project_id, scope_for_project_id(project_id)
    return project_identity(project_root)
