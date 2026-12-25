"""Emit plan cloud views when a CLI plan run ends.

Observational only: a failure while emitting the end snapshot or pushing
pending cloud events must never change a plan run's outcome or exit code.
"""

from __future__ import annotations

import logging
from typing import Any

from snodo.infrastructure.cloud_sync import push_pending_events
from snodo.infrastructure.plan_detail_emit import emit_plan_cloud_views

_logger = logging.getLogger(__name__)


def emit_plan_end(audit_log: Any, project_root: Any, plan_name: str) -> None:
    """Emit the plan's cloud views at run end, then push pending events; never raises."""
    try:
        emit_plan_cloud_views(audit_log, project_root, plan_name)
    except Exception:  # noqa: BLE001 — an end emit must not break a plan run
        _logger.debug("plan end emit skipped for %s", plan_name, exc_info=True)
    try:
        push_pending_events(project_root)
    except Exception:  # noqa: BLE001 — an end push must not break a plan run
        _logger.debug("plan end cloud push skipped for %s", plan_name, exc_info=True)
