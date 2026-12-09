"""Plain-data delivery and gate history for dashboard consumers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TypedDict

from snodo.web.flow import flow_metrics
from snodo.web.gates import gate_records, summarize_gates


class LandedDay(TypedDict):
    date: str
    landed: int


class ValidatorCount(TypedDict):
    validator: str
    count: int


class GateRecord(TypedDict):
    time: str
    task_id: str
    plan: str | None
    stopping_validator: str | None
    outcome: str
    resolution: str


class DeliverySummary(TypedDict):
    window_days: int
    landed: int | None
    landed_by_day: list[LandedDay] | None
    median_flow_seconds: float | None
    first_try_rate: float | None
    efficiency: float | None
    note: str | None


class GatesSummary(TypedDict):
    window_days: int
    sent_back: int | None
    landed_after_retry: int | None
    needs_action: int | None
    by_validator: list[ValidatorCount] | None
    records: list[GateRecord] | None
    note: str | None


def delivery_summary(
    project_path: str | Path, window_days: int, now: datetime | None = None,
) -> DeliverySummary:
    """Return web-equivalent delivery metrics, marking absent data unavailable."""
    window = max(0, int(window_days))
    if not (Path(project_path) / ".snodo").is_dir():
        return {
            "window_days": window, "landed": None, "landed_by_day": None,
            "median_flow_seconds": None, "first_try_rate": None,
            "efficiency": None, "note": "No .snodo data is available.",
        }
    try:
        metrics = flow_metrics(project_path, window, now)
    except (OSError, ValueError, TypeError):
        metrics = None
    if metrics is None:
        return {
            "window_days": window, "landed": None, "landed_by_day": None,
            "median_flow_seconds": None, "first_try_rate": None,
            "efficiency": None, "note": "Delivery data could not be read.",
        }
    return {
        "window_days": window, "landed": metrics["landed"],
        "landed_by_day": metrics["landed_by_day"],
        "median_flow_seconds": metrics["median_flow_seconds"],
        "first_try_rate": metrics["first_try_rate"],
        "efficiency": metrics["efficiency"], "note": None,
    }


def gates_summary(
    project_path: str | Path, window_days: int, now: datetime | None = None,
) -> GatesSummary:
    """Return web-equivalent gate counts and the twenty newest send-backs."""
    window = max(0, int(window_days))
    if not (Path(project_path) / ".snodo").is_dir():
        return {
            "window_days": window, "sent_back": None, "landed_after_retry": None, "needs_action": None,
            "by_validator": None, "records": None,
            "note": "No .snodo data is available.",
        }
    try:
        rows = gate_records(project_path, window, now)
        totals = summarize_gates(rows)
    except (OSError, ValueError, TypeError):
        return {
            "window_days": window, "sent_back": None, "landed_after_retry": None, "needs_action": None,
            "by_validator": None, "records": None,
            "note": "Gate data could not be read.",
        }
    ordered = sorted(rows, key=lambda row: row["when"], reverse=True)
    newest = [row for row in ordered if row.get("resolution") in {"needs_action", "pending"}]
    newest.extend([row for row in ordered if row.get("resolution") not in {"needs_action", "pending"}][:20])
    newest.sort(key=lambda row: row["when"], reverse=True)
    return {
        "window_days": window, "sent_back": totals["sent_back"],
        "landed_after_retry": totals["landed_after_retry"],
        "needs_action": totals["needs_action"],
        "by_validator": totals["by_validator"],
        "records": [{
            "time": row["when"], "task_id": row["task"], "plan": row["plan"],
            "stopping_validator": row["validator"], "outcome": row["outcome"],
            "resolution": row["resolution"],
        } for row in newest],
        "note": None,
    }
