"""Build read-only recon rows for the local dashboard snapshot."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

_DAY_SECONDS = 24 * 60 * 60
_FINISHED_LIMIT = 10


def _timestamp(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            return None
    return None


def build_recon_rows(project_root: str | Path, now: float | None = None) -> list[dict[str, Any]]:
    """Return running and recent finished recons without modifying project files."""
    current = datetime.now(timezone.utc).timestamp() if now is None else float(now)
    directory = Path(project_root) / ".snodo" / "recons"
    running: list[tuple[float, dict[str, Any]]] = []
    finished: list[tuple[float, dict[str, Any]]] = []
    try:
        recon_dirs = list(directory.iterdir())
    except OSError:
        return []

    for recon_dir in recon_dirs:
        try:
            state = json.loads((recon_dir / "state.json").read_text(encoding="utf-8"))
            if not recon_dir.is_dir() or not isinstance(state, dict):
                continue
            status = state.get("status")
            created = _timestamp(state.get("created_at"))
            completed = _timestamp(state.get("completed_at"))
            if not isinstance(status, str) or created is None:
                continue
            if status == "running":
                sort_stamp = created
            elif status in {"complete", "failed"} and completed is not None and current - completed <= _DAY_SECONDS:
                sort_stamp = completed
            else:
                continue

            agents = state.get("agents")
            agent_count = len(agents) if isinstance(agents, list) else 0
            try:
                results = json.loads((recon_dir / "results.json").read_text(encoding="utf-8"))
                agents_done = len(results) if isinstance(results, list) else 0
            except (OSError, ValueError):
                agents_done = 0
            query = state.get("query")
            summary = " ".join(query.splitlines()).strip() if isinstance(query, str) else ""
            if len(summary) > 100:
                summary = summary[:97].rstrip() + "..."
            row = {
                "id": str(state.get("recon_id") or recon_dir.name),
                "query": summary,
                "status": status,
                "agent_count": agent_count,
                "agents_done": agents_done,
                "started_at": state.get("created_at"),
                "finished_at": state.get("completed_at"),
                "age_seconds": max(0.0, current - created),
            }
            (running if status == "running" else finished).append((sort_stamp, row))
        except (OSError, ValueError, TypeError):
            continue

    running.sort(key=lambda item: item[0], reverse=True)
    finished.sort(key=lambda item: item[0], reverse=True)
    rows = running + finished[:_FINISHED_LIMIT]
    rows.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in rows]
