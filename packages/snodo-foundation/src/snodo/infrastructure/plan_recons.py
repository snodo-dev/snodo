"""Read recons that ran during a plan's planning window.

No recon-to-plan link is stored today, so the link is inferred from time:
a recon belongs to the plan when it was created at or after the intent's
``created_at`` and at or before the caller's upper bound.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_MAX_RECONS = 20


def _parse_epoch(value: Any) -> float | None:
    """Parse an ISO 8601 string to epoch seconds, or return None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _number(value: Any) -> float | None:
    """Return a finite float for a numeric value, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _read_state(path: Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _read_results(path: Path) -> list | None:
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return None
    return data if isinstance(data, list) else None


def _agent_counts(results: list | None) -> tuple[int, int]:
    """Return ``(succeeded, failed)``; both are 0 when results are unreadable."""
    if results is None:
        return 0, 0
    failed = sum(
        1
        for entry in results
        if isinstance(entry, dict)
        and isinstance(entry.get("error"), str)
        and entry["error"]
    )
    return len(results) - failed, failed


def plan_recons(project_path: Any, intent_created_at: Any, until: Any) -> list[dict]:
    """List recons in the inclusive planning window, oldest first, capped at 20.

    A missing, empty or unparseable intent time returns an empty list. Every
    failure path returns a list; unreadable or malformed recon folders are
    skipped. Only ``recon_id`` and timing/agent counts leave this module —
    queries, paths, agent names and result text are never included.
    """
    try:
        since = _parse_epoch(intent_created_at)
        if since is None:
            return []
        if until is not None:
            until = _number(until)
            if until is None:
                return []
        recons_dir = Path(project_path) / ".snodo" / "recons"
        if not recons_dir.is_dir():
            return []
        rows: list[dict] = []
        for entry in recons_dir.iterdir():
            try:
                if not entry.is_dir():
                    continue
                state = _read_state(entry / "state.json")
                if state is None:
                    continue
                created_at = _number(state.get("created_at"))
                if created_at is None:
                    continue
                status = state.get("status")
                if not isinstance(status, str) or not status:
                    continue
                if created_at < since or (until is not None and created_at > until):
                    continue
                completed_at = state.get("completed_at")
                if completed_at is None:
                    completed = None
                else:
                    completed = _number(completed_at)
                    if completed is None:
                        continue
                agents = state.get("agents")
                agent_count = len(agents) if isinstance(agents, list) else 0
                recon_id = state.get("recon_id")
                if not isinstance(recon_id, str) or not recon_id:
                    recon_id = entry.name
                succeeded, failed = _agent_counts(_read_results(entry / "results.json"))
                rows.append({
                    "recon_id": recon_id,
                    "created_at": created_at,
                    "completed_at": completed,
                    "status": status,
                    "agent_count": agent_count,
                    "succeeded_agents": succeeded,
                    "failed_agents": failed,
                    "inferred": True,
                })
            except Exception:
                continue
        rows.sort(key=lambda row: (row["created_at"], row["recon_id"]))
        return rows[-_MAX_RECONS:]
    except Exception:
        return []
