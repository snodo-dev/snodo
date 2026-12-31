"""Per-lease liveness wire shaping and interface 12 join-key annotation."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from snodo.infrastructure.cloud_interface import (
    CLOUD_INTERFACE_V6,
    CLOUD_INTERFACE_V12,
    CLOUD_INTERFACE_V14,
)
from snodo.infrastructure.liveness_reviews import REVIEW_MIN_INTERFACE

_logger = logging.getLogger(__name__)

JOIN_MIN_INTERFACE = CLOUD_INTERFACE_V12
RECON_AGENTS_MIN_INTERFACE = CLOUD_INTERFACE_V14
REVIEWS_MIN_INTERFACE = REVIEW_MIN_INTERFACE


def plan_waves(plan_path: Path) -> list | None:
    """The plan's wave structure from plan.yml; None when absent or unreadable.

    A plan with no readable plan.yml is not dropped — its task detail rides
    directly on the plan node — because a snapshot that loses *one*
    relationship still carries the truth about the rest (Fixes #303).
    """
    plan_file = plan_path / "plan.yml"
    if not plan_file.is_file():
        return None
    try:
        import yaml
        with open(plan_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as exc:  # noqa: BLE001 — an unreadable plan reads shapeless
        _logger.debug("liveness: %s unreadable: %s", plan_file, exc)
        return None
    waves = data.get("waves") if isinstance(data, dict) else None
    return waves if isinstance(waves, list) else None


def known_plan_task_ids(plans_dir: Path) -> set[str]:
    """Every task id declared by a plan's status or plan file."""
    task_ids: set[str] = set()
    if not plans_dir.is_dir():
        return task_ids
    for plan_path in plans_dir.iterdir():
        if not plan_path.is_dir():
            continue
        try:
            with open(plan_path / "status.json", "r", encoding="utf-8") as f:
                status = json.load(f)
        except (OSError, ValueError):
            status = None
        entries = status.get("tasks") if isinstance(status, dict) else None
        if isinstance(entries, dict):
            task_ids.update(str(task_id) for task_id in entries)
        for wave in plan_waves(plan_path) or []:
            if isinstance(wave, dict):
                task_ids.update(
                    str(task_id) for task_id in wave.get("tasks") or []
                )
    return task_ids


def project_row(
    row: dict, *, task_ref: str | None = None, extras: bool = True,
) -> dict:
    """Project one task or job record onto the snapshot's wire row keys.

    The collector row build, the nested job rows and the top-level rows all
    go through here so their key sets cannot drift. *task_ref* overrides a
    row's own reference; ``extras=False`` omits the task-only fields.
    """
    wire = {key: row[key] for key in ("id", "status", "started_at") if key in row}
    keys = ("completed_at", "progress", "progress_at") if extras else (
        "progress", "progress_at",
    )
    for key in keys:
        if row.get(key) is not None:
            wire[key] = row[key]
    if extras:
        for key in ("wave_id", "plan"):
            if row.get(key):
                wire[key] = row[key]
    if task_ref is None:
        task_ref = row.get("task_ref")
    if task_ref:
        wire["task_ref"] = task_ref
    return wire


def annotate_plans(plans: list[dict]) -> list[dict]:
    """Set each plan node's ``plan_name`` to its folder ``name``."""
    for plan in plans:
        plan["plan_name"] = plan["name"]
    return plans


def _strip_task(task: dict) -> dict:
    stripped = {key: value for key, value in task.items() if key != "task_ref"}
    if "jobs" in stripped:
        stripped["jobs"] = [
            {key: value for key, value in job.items() if key != "task_ref"}
            for job in stripped["jobs"]
        ]
    return stripped


def _strip_wave(wave: dict) -> dict:
    stripped = dict(wave)
    if "tasks" in stripped:
        stripped["tasks"] = [_strip_task(task) for task in stripped["tasks"]]
    return stripped


def _strip_join_from_plan(plan: dict) -> dict:
    stripped = {key: value for key, value in plan.items() if key != "plan_name"}
    if "waves" in stripped:
        stripped["waves"] = [_strip_wave(wave) for wave in stripped["waves"]]
    if "tasks" in stripped:
        stripped["tasks"] = [_strip_task(task) for task in stripped["tasks"]]
    return stripped


def snapshot_body(
    *,
    session_id: str,
    project_id: str,
    scope: str,
    display_name: str,
    run_started_at: str | None,
    plans: list,
    tasks: list,
    jobs: list,
    recons: list,
    calls: list,
    task_status_counts: dict,
    job_status_counts: dict,
    last_event: dict | None,
    last_activity_at: str | None,
    snapshot_at: str,
) -> dict:
    """Assemble the top-level liveness snapshot body with its wire keys."""
    return {
        "session_id": session_id,
        "project_id": project_id,
        "scope": scope,
        "display_name": display_name,
        "run_started_at": run_started_at,
        "plans": plans,
        "tasks": tasks,
        "jobs": jobs,
        "recons": recons,
        "calls": calls,
        "task_status_counts": task_status_counts,
        "job_status_counts": job_status_counts,
        "last_event": last_event,
        "last_activity_at": last_activity_at,
        "snapshot_at": snapshot_at,
    }


def wire_for_lease(snapshot: dict, interface_version: int | None) -> dict:
    """Return the snapshot body for a lease without mutating *snapshot*.

    Leases below v6 lose local recons and plan queues; leases below v12 also
    lose the join keys (``plan_name``, task and nested-job ``task_ref``, and
    ``calls``); leases below v14 lose per-agent recon progress; leases below
    v16 lose review entries. Top-level job rows keep their existing
    ``task_ref``.
    """
    version = interface_version or 0
    join_visible = version >= JOIN_MIN_INTERFACE
    agents_visible = version >= RECON_AGENTS_MIN_INTERFACE
    reviews_visible = version >= REVIEWS_MIN_INTERFACE
    queue_visible = version >= CLOUD_INTERFACE_V6
    body: dict[str, Any] = {}
    for key, value in snapshot.items():
        if key == "recons":
            if not queue_visible:
                continue
            if not reviews_visible:
                value = [
                    recon for recon in value
                    if not (
                        isinstance(recon, dict)
                        and (
                            recon.get("kind") == "review"
                            or str(recon.get("id") or "").startswith("review_")
                        )
                    )
                ]
            if not agents_visible:
                value = [
                    {k: v for k, v in recon.items() if k != "agents"}
                    for recon in value
                ]
        if key == "calls" and not join_visible:
            continue
        if key == "plans":
            shaped = []
            for plan in value:
                if not queue_visible:
                    plan = {k: v for k, v in plan.items() if k != "queue"}
                shaped.append(plan if join_visible else _strip_join_from_plan(plan))
            value = shaped
        elif key == "tasks" and not join_visible:
            value = [_strip_task(task) for task in value]
        body[key] = value
    return body
