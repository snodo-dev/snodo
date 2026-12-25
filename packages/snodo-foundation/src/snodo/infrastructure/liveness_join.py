"""Per-lease liveness wire shaping and interface 12 join-key annotation."""

from __future__ import annotations

from typing import Any

from snodo.infrastructure.cloud_interface import (
    CLOUD_INTERFACE_V6,
    CLOUD_INTERFACE_V12,
)

JOIN_MIN_INTERFACE = CLOUD_INTERFACE_V12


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


def wire_for_lease(snapshot: dict, interface_version: int | None) -> dict:
    """Return the snapshot body for a lease without mutating *snapshot*.

    Leases below v6 lose local recons and plan queues; leases below v12 also
    lose the join keys (``plan_name``, task and nested-job ``task_ref``, and
    ``calls``). Top-level job rows keep their existing ``task_ref``.
    """
    version = interface_version or 0
    join_visible = version >= JOIN_MIN_INTERFACE
    queue_visible = version >= CLOUD_INTERFACE_V6
    body: dict[str, Any] = {}
    for key, value in snapshot.items():
        if key == "recons" and not queue_visible:
            continue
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
