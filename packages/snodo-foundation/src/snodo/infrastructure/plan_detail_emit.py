"""Emit the cloud plan-detail audit event when a plan's detail changes.

Callers propose plans, start runs and write plan statuses. This helper owns
the common path: gate on cloud sync and a compatible lease, build the detail,
redact secrets, deduplicate by its content digest, append the ``plan_detail``
event and atomically remember the digest. It never raises, so a plan write or
a run cannot fail because the cloud snapshot could not be emitted.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from snodo.infrastructure import cloud_lease, cloud_sync
from snodo.infrastructure.plan_detail import build_plan_detail
from snodo.infrastructure.plan_detail_payload import (
    build_plan_detail_payload,
    plan_detail_digest,
)
from snodo.infrastructure.plan_files import _redact
from snodo.infrastructure.plan_graph_emit import emit_plan_graph
from snodo.infrastructure.state import atomic_update_json

_logger = logging.getLogger(__name__)

DIGESTS_FILENAME = "plan_detail_digests.json"
_DETAIL_INTERFACE_VERSION = 11
_RECONS_INTERFACE_VERSION = 13
_DEFAULT_INTERFACE_VERSION = 5


def _load_digests(path: Path) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _lease_supports_detail() -> bool:
    """Return whether the cached lease (or its absence) allows plan detail."""
    try:
        lease = cloud_lease.get_current_lease()
    except Exception:
        return False
    if lease is None:
        return True
    version = getattr(lease, "interface_version", None)
    if version is None:
        version = _DEFAULT_INTERFACE_VERSION
    try:
        return int(version) >= _DETAIL_INTERFACE_VERSION
    except (TypeError, ValueError):
        return False


def _lease_supports_recons() -> bool:
    """Return whether the cached lease advertises interface 13 or later."""
    try:
        lease = cloud_lease.get_current_lease()
    except Exception:
        return False
    if lease is None:
        return False
    version = getattr(lease, "interface_version", None)
    if version is None:
        return False
    try:
        return int(version) >= _RECONS_INTERFACE_VERSION
    except (TypeError, ValueError):
        return False


def emit_plan_detail(
    audit_log: Any,
    project_root: str | Path,
    plan_name: str,
    force: bool = False,
) -> bool:
    """Append a ``plan_detail`` event for *plan_name* when it changed.

    Returns ``True`` only when an event was appended. With cloud sync off or
    a cached lease below interface 11, nothing is built, written or
    deduplicated. The optional ``recons`` key is dropped from the emitter's
    copy unless the cached lease advertises interface 13 or later, before the
    payload and digest are built. The digest cache lives at the top of the
    project's private state folder, never inside a plan folder.
    """
    try:
        if not cloud_sync._should_sync():
            return False
        if not _lease_supports_detail():
            return False

        detail = build_plan_detail(project_root, plan_name)
        if detail is None:
            return False
        if not _lease_supports_recons():
            detail = {key: value for key, value in detail.items() if key != "recons"}
        redacted = _redact(detail)
        payload = build_plan_detail_payload(redacted, plan_name, project_root)
        if payload is None:
            return False

        digest = plan_detail_digest(payload)
        snodo_dir = Path(project_root) / ".snodo"
        digests_path = snodo_dir / DIGESTS_FILENAME
        digests = _load_digests(digests_path)
        if not force and digests.get(plan_name) == digest:
            return False

        audit_log.append_event("plan_detail", payload)

        def _store(data: dict[str, Any]) -> None:
            data[plan_name] = digest

        atomic_update_json(snodo_dir, DIGESTS_FILENAME, _store, strict=True)
        return True
    except Exception:
        _logger.debug("plan_detail emit skipped for %s", plan_name, exc_info=True)
        return False


def emit_plan_cloud_views(
    audit_log: Any,
    project_root: str | Path,
    plan_name: str,
    queue: str | None = None,
    force: bool = False,
) -> None:
    """Emit both cloud views of a plan: the graph and the detail.

    Each emitter runs in its own try block so one failure does not skip the
    other. Never raises.
    """
    try:
        emit_plan_graph(audit_log, project_root, plan_name, queue=queue, force=force)
    except Exception:
        _logger.debug("plan_graph view emit skipped for %s", plan_name, exc_info=True)
    try:
        emit_plan_detail(audit_log, project_root, plan_name, force=force)
    except Exception:
        _logger.debug("plan_detail view emit skipped for %s", plan_name, exc_info=True)
