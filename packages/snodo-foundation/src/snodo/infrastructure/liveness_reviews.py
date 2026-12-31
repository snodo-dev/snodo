"""Running review records shaped for the live snapshot and fast report."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, TypedDict

from snodo.infrastructure import review_runs
from snodo.infrastructure.cloud_interface import CLOUD_INTERFACE_V16

_logger = logging.getLogger(__name__)

REVIEW_MIN_INTERFACE = CLOUD_INTERFACE_V16
REVIEWS_MIN_INTERFACE = REVIEW_MIN_INTERFACE
REVIEW_KIND = "review"


class LivenessReviewAgent(TypedDict):
    """One review model's progress as the snapshot carries it."""

    lane: int
    model: str
    turns: int
    last_event: str | None
    last_tool: str | None
    last_activity_at: str | None


class LivenessReview(TypedDict):
    """One running review in the snapshot's ``recons`` list."""

    id: str
    kind: str
    started_at: str | None
    agent_count: int
    origin: str
    agents: list[LivenessReviewAgent]


def _records(project_root: str | Path) -> list[dict[str, Any]]:
    """Read live running review records for one repository, skipping failures."""
    try:
        records = review_runs.running_review_runs(project_root)
    except Exception as exc:  # noqa: BLE001 — an unreadable store is skipped
        _logger.debug("liveness: review records unreadable: %s", exc)
        return []
    return [
        record for record in records
        if isinstance(record, dict)
        and record.get("id")
        and record.get("status") == review_runs.STATUS_RUNNING
    ]


def _models(record: dict[str, Any]) -> list[dict[str, Any]]:
    models = record.get("models")
    if not isinstance(models, list):
        return []
    return [model for model in models if isinstance(model, dict)]


def _last_event(model: dict[str, Any]) -> str | None:
    if model.get("answered"):
        return "finish"
    steps = model.get("steps")
    if isinstance(steps, int) and not isinstance(steps, bool) and steps > 0:
        return "tool_turn"
    return "start"


def _snapshot_review(record: dict[str, Any]) -> LivenessReview:
    models = _models(record)
    agents: list[LivenessReviewAgent] = []
    for lane, model in enumerate(models):
        steps = model.get("steps")
        turns = steps if isinstance(steps, int) and not isinstance(steps, bool) else 0
        agents.append({
            "lane": lane,
            "model": str(model.get("model") or ""),
            "turns": max(0, turns),
            "last_event": _last_event(model),
            "last_tool": None,
            "last_activity_at": None,
        })
    entry: dict[str, Any] = {
        "id": str(record["id"]),
        "kind": REVIEW_KIND,
        "started_at": record.get("started_at"),
        "agent_count": len(models),
        "origin": "ci" if record.get("ci") else "local",
        "agents": agents,
    }
    for key in ("base", "head"):
        value = record.get(key)
        if isinstance(value, str) and value:
            entry[key] = value
    pull_request = record.get("pull_request")
    if isinstance(pull_request, int) and not isinstance(pull_request, bool):
        entry["pull_request"] = pull_request
    return entry  # type: ignore[return-value]


def collect_reviews(project_root: str | Path) -> list[LivenessReview]:
    """Running reviews in the snapshot's recon-entry shape."""
    return [_snapshot_review(record) for record in _records(project_root)]


def collect_fast_reviews(project_root: str | Path) -> list[dict[str, Any]]:
    """Running reviews in the fast-report shape, omitting answered models."""
    entries: list[dict[str, Any]] = []
    for record in _records(project_root):
        models = _models(record)
        agents = [
            {"lane": lane, "model": str(model.get("model") or "")}
            for lane, model in enumerate(models)
            if not model.get("answered")
        ]
        entries.append({
            "id": str(record["id"]),
            "kind": REVIEW_KIND,
            "started_at": record.get("started_at"),
            "agents": agents,
        })
    return entries
