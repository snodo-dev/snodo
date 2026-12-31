"""Build read-only recon and review rows for the local dashboard snapshot."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from snodo.infrastructure.review_runs import (
    STATUS_COMPLETE,
    STATUS_FAILED,
    STATUS_RUNNING,
    ModelRecord,
    ReviewRecord,
    list_review_runs,
)

_DAY_SECONDS = 24 * 60 * 60
_FINISHED_LIMIT = 10
_SUMMARY_LIMIT = 100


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
    """Return running and recent finished recons and reviews without writes."""
    current = datetime.now(timezone.utc).timestamp() if now is None else float(now)
    running, finished = _recon_entries(project_root, current)
    review_running, review_finished = _review_entries(project_root, current)
    running.extend(review_running)
    finished.extend(review_finished)
    running.sort(key=lambda item: item[0], reverse=True)
    finished.sort(key=lambda item: item[0], reverse=True)
    rows = running + finished[:_FINISHED_LIMIT]
    rows.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in rows]


def _recon_entries(
    project_root: str | Path, current: float,
) -> tuple[list[tuple[float, dict[str, Any]]], list[tuple[float, dict[str, Any]]]]:
    directory = Path(project_root) / ".snodo" / "recons"
    running: list[tuple[float, dict[str, Any]]] = []
    finished: list[tuple[float, dict[str, Any]]] = []
    try:
        recon_dirs = list(directory.iterdir())
    except OSError:
        return running, finished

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
            if status == STATUS_RUNNING:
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
            if len(summary) > _SUMMARY_LIMIT:
                summary = summary[:_SUMMARY_LIMIT - 3].rstrip() + "..."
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
            (running if status == STATUS_RUNNING else finished).append((sort_stamp, row))
        except (OSError, ValueError, TypeError):
            continue

    return running, finished


def _review_entries(
    project_root: str | Path, current: float,
) -> tuple[list[tuple[float, dict[str, Any]]], list[tuple[float, dict[str, Any]]]]:
    running: list[tuple[float, dict[str, Any]]] = []
    finished: list[tuple[float, dict[str, Any]]] = []
    try:
        records = list_review_runs(project_root)
    except Exception:
        return running, finished
    for record in records:
        try:
            status = record.get("status")
            started = _timestamp(record.get("started_at"))
            if not isinstance(status, str) or started is None:
                continue
            if status == STATUS_RUNNING:
                sort_stamp = started
            else:
                ended = _timestamp(record.get("ended_at"))
                if status not in {STATUS_COMPLETE, STATUS_FAILED} or ended is None or current - ended > _DAY_SECONDS:
                    continue
                sort_stamp = ended
            models = record.get("models")
            model_rows = models if isinstance(models, list) else []
            answered = sum(1 for model in model_rows if _model_answered(model))
            row = {
                "id": str(record.get("id") or ""),
                "query": _review_summary(record),
                "status": status,
                "agent_count": len(model_rows),
                "agents_done": answered,
                "started_at": record.get("started_at"),
                "finished_at": record.get("ended_at"),
                "age_seconds": max(0.0, current - started),
            }
            (running if status == STATUS_RUNNING else finished).append((sort_stamp, row))
        except (OSError, ValueError, TypeError):
            continue
    return running, finished


def _model_answered(model: ModelRecord) -> bool:
    if isinstance(model, dict) or hasattr(model, "get"):
        return bool(model.get("answered"))
    return bool(getattr(model, "answered", False))


def _review_summary(record: ReviewRecord) -> str:
    pull_request = record.get("pull_request")
    base = record.get("base")
    head = record.get("head")
    if pull_request is not None and str(pull_request).strip():
        compared = f"#{pull_request}"
    elif base and head:
        compared = f"{base}..{head}"
    elif base or head:
        compared = str(base or head)
    else:
        compared = "a change"
    summary = f"Review {compared}"
    findings = record.get("findings")
    if isinstance(findings, int) and not isinstance(findings, bool):
        noun = "finding" if findings == 1 else "findings"
        summary += f" · {findings} {noun}"
    return summary
