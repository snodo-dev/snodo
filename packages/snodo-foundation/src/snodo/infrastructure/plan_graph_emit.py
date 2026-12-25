"""Emit the cloud plan-graph audit event when the graph changes.

Callers propose plans, start runs and write plan statuses. This helper owns
the common path: gate on cloud sync, build the graph, deduplicate by its
content digest, append the ``plan_graph`` event and atomically remember the
digest. It never raises, so a plan write or a run cannot fail because the
cloud snapshot could not be emitted.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from snodo.infrastructure import cloud_sync
from snodo.infrastructure.plan_graph import build_plan_graph, plan_graph_digest
from snodo.infrastructure.state import atomic_update_json

_logger = logging.getLogger(__name__)

DIGESTS_FILENAME = "plan_graph_digests.json"


def _load_digests(path: Path) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def emit_plan_graph(
    audit_log: Any,
    project_root: str | Path,
    plan_name: str,
    queue: str | None = None,
    force: bool = False,
) -> bool:
    """Append a ``plan_graph`` event for *plan_name* when it changed.

    Returns ``True`` only when an event was appended. With cloud sync off,
    nothing is built or written. The digest cache lives at the top of the
    project's private state folder, never inside a plan folder.
    """
    try:
        if not cloud_sync._should_sync():
            return False

        graph = build_plan_graph(project_root, plan_name, queue=queue)
        if graph is None:
            return False

        digest = plan_graph_digest(graph)
        snodo_dir = Path(project_root) / ".snodo"
        digests_path = snodo_dir / DIGESTS_FILENAME
        digests = _load_digests(digests_path)
        if not force and digests.get(plan_name) == digest:
            return False

        audit_log.append_event("plan_graph", graph)

        def _store(data: dict[str, Any]) -> None:
            data[plan_name] = digest

        atomic_update_json(snodo_dir, DIGESTS_FILENAME, _store, strict=True)
        return True
    except Exception:
        _logger.debug("plan_graph emit skipped for %s", plan_name, exc_info=True)
        return False
