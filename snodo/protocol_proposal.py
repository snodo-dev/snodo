"""Read and consume the pending protocol edit proposal from session state.

FILE: snodo/protocol_proposal.py

The proposal lives in the active session checkpoint under
``decisions["pending_decisions"][PROTOCOL_PROPOSAL_KEY]``. The MCP tool writes
it; the command line and the dashboard read and consume it through these
helpers so both agree on what counts as a proposal. This module only touches
the session checkpoint and leaves the protocol file and signing to callers.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.state import read_state
from snodo.mcp.decision_handlers import PROTOCOL_EDIT_TYPE, PROTOCOL_PROPOSAL_KEY


_PENDING_DECISIONS_KEY = "pending_decisions"
_REQUIRED_FIELDS = ("edits", "etag", "justification")
_IDENTITY_FIELDS = ("timestamp", "etag", "edits")


def _active_session(project_root: str) -> tuple[Any, SessionManager] | None:
    """Return the active session and its manager, or ``None`` when unavailable."""
    try:
        state = read_state(project_root)
        mode = state.current_mode
        if not mode:
            return None
        manager = SessionManager()
        session = manager.get_active_session(mode, project_root)
    except Exception:
        return None
    if session is None:
        return None
    return session, manager


def _pending_decisions(session: Any) -> dict[str, Any] | None:
    """Return the pending-decisions mapping for a session, if well-formed."""
    decisions = getattr(session.checkpoint, "decisions", None)
    if not isinstance(decisions, dict):
        return None
    pending = decisions.get(_PENDING_DECISIONS_KEY)
    if not isinstance(pending, dict):
        return None
    return pending


def read_protocol_proposal(project_root: str) -> dict[str, Any] | None:
    """Return the stored protocol proposal, or ``None`` when there is none.

    Missing modes, missing sessions, missing entries, entries of another type,
    and entries lacking ``edits``, ``etag`` or ``justification`` all return
    ``None`` rather than raising.
    """
    found = _active_session(project_root)
    if found is None:
        return None
    session, _manager = found
    try:
        pending = _pending_decisions(session)
        if pending is None:
            return None
        proposal = pending.get(PROTOCOL_PROPOSAL_KEY)
        if not isinstance(proposal, dict):
            return None
        if proposal.get("type") != PROTOCOL_EDIT_TYPE:
            return None
        for field in _REQUIRED_FIELDS:
            if field not in proposal or proposal[field] is None:
                return None
        return proposal
    except Exception:
        return None


def _matches_proposal(stored: Any, expected: Any) -> bool:
    if not isinstance(stored, dict) or not isinstance(expected, dict):
        return False
    if stored.get("type") != PROTOCOL_EDIT_TYPE:
        return False
    for field in _IDENTITY_FIELDS:
        if field not in stored or field not in expected:
            return False
        if stored[field] != expected[field]:
            return False
    return True


def _warn_not_recorded(exc: Exception) -> None:
    print(
        "Warning: the proposal was removed, but it could not be recorded in "
        f"the audit log: {exc}",
        file=sys.stderr,
    )


def _update_pending_decisions(project_root, session, manager, pending) -> None:
    """Persist pending_decisions with the project audit log attached."""
    from snodo.infrastructure.audit import AuditLog

    audit_path = str(Path(project_root) / ".snodo" / "audit.log")
    try:
        audit_log = AuditLog(audit_path)
    except Exception as exc:
        _warn_not_recorded(exc)
        manager.update_decision(
            session.session_id, _PENDING_DECISIONS_KEY, pending,
        )
        return
    try:
        audited = SessionManager(audit_log=audit_log)
        audited.update_decision(
            session.session_id, _PENDING_DECISIONS_KEY, pending,
        )
    except Exception as exc:
        _warn_not_recorded(exc)
        manager.update_decision(
            session.session_id, _PENDING_DECISIONS_KEY, pending,
        )


def consume_protocol_proposal(
    project_root: str, expected: dict[str, Any]
) -> bool:
    """Remove the stored proposal when it matches ``expected``.

    Matching compares ``timestamp``, ``etag`` and ``edits``. When the stored
    proposal matches, only the reserved protocol key is removed and the
    remaining pending decisions are written back through the session manager;
    other entries stay untouched. Returns whether an entry was removed.
    """
    found = _active_session(project_root)
    if found is None:
        return False
    session, manager = found
    try:
        pending = _pending_decisions(session)
        if pending is None:
            return False
        stored = pending.get(PROTOCOL_PROPOSAL_KEY)
    except Exception:
        return False
    if not _matches_proposal(stored, expected):
        return False
    del pending[PROTOCOL_PROPOSAL_KEY]
    _update_pending_decisions(project_root, session, manager, pending)
    return True
