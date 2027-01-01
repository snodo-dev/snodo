"""Decision proposal tool handlers for the MCP server.

FILE: snodo/mcp/decision_handlers.py

Mirrors the ModelToolHandler / JobToolHandler pattern.  Stores unsigned
proposals in session checkpoint decisions so the human CLI path
('snodo authorize') can review and RS256-sign them.

Proposal fields are kept as supplied, matching the escalation path; AuditLog
bounds oversized event data at its event byte budget.
"""

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from snodo.infrastructure.state import read_state
from snodo.infrastructure.session import SessionManager
from snodo.protocols.capabilities import (
    PROTOCOL_APPLY_INSTRUCTION,
    PROTOCOL_EDIT_TYPE,
    PROTOCOL_PROPOSAL_KEY,
)

logger = logging.getLogger(__name__)


class _BestEffortAuditLog:
    """Write proposal events without letting an audit failure lose the proposal.

    ``SessionManager.update_decision`` saves the checkpoint before it audits, so
    a failed append leaves the proposal on disk. Swallowing the append failure
    keeps the tool's answer unchanged, as it was before an audit log was wired.
    """

    def __init__(self, audit_log: Any):
        self._audit_log = audit_log

    def append_event(self, event_type: str, data: Dict[str, Any]) -> Any:
        try:
            return self._audit_log.append_event(event_type, data)
        except Exception as exc:  # noqa: BLE001 — audit is best effort here
            logger.debug(
                "Could not write %s audit event for a decision proposal: %s",
                event_type, exc,
            )
            return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._audit_log, name)


class DecisionToolHandler:
    """Handles propose_adjudicate, propose_set_model and propose_protocol_edit calls."""

    def __init__(self, project_root: str, audit_log: Any = None):
        self.project_root = project_root
        self._audit_log = audit_log

    def _resolve_audit_log(self) -> Any:
        """Return the project audit log for proposal events, or None if unavailable."""
        if self._audit_log is not None:
            return _BestEffortAuditLog(self._audit_log)
        try:
            from snodo.infrastructure import audit as audit_module
            path = Path(self.project_root) / ".snodo" / "audit.log"
            audit_log = audit_module.get_audit_log(str(path))
            if Path(audit_log.log_path).resolve() != path.resolve():
                # A coder-subprocess redirect must not move a proposal event
                # away from the project's own chain.
                audit_log = audit_module.AuditLog(str(path))
            return _BestEffortAuditLog(audit_log)
        except Exception as exc:  # noqa: BLE001 — proposal still stored without audit
            logger.debug("Could not resolve audit log for proposals: %s", exc)
            return None

    @staticmethod
    def _unchanged_proposal(existing: Any, proposal: Dict[str, Any]) -> bool:
        """True when *existing* is the same proposal apart from its timestamp."""
        if not isinstance(existing, dict):
            return False
        existing_fields = {k: v for k, v in existing.items() if k != "timestamp"}
        proposal_fields = {k: v for k, v in proposal.items() if k != "timestamp"}
        return existing_fields == proposal_fields

    def _get_active_session(self, audit_log: Any = None) -> Any:
        project_root = self.project_root
        state = read_state(project_root)
        mode = state.current_mode or "producer"
        mgr = SessionManager(audit_log=audit_log)
        session = mgr.get_active_session(mode, project_root)
        if session is None:
            from snodo.mcp.server import MCPError
            raise MCPError(
                f"No active session for mode={mode}. "
                "Start a session first (run a task in this mode)."
            )
        return session, mgr

    def handle_propose_adjudicate(self, arguments: Dict[str, Any]) -> dict:
        """Store an adjudication proposal in pending_decisions.

        Args:
            arguments: task_id, validator_id, decision, justification.

        Returns:
            ``{"status": "pending", "task_id": ..., "instruction": "..."}``
        """
        task_id = arguments.get("task_id", "")
        validator_id = arguments.get("validator_id", "")
        decision = arguments.get("decision", "")
        justification = arguments.get("justification", "")

        from snodo.mcp.server import MCPError

        if not task_id:
            raise MCPError("propose_adjudicate requires task_id")
        if not validator_id:
            raise MCPError("propose_adjudicate requires validator_id")
        if decision not in ("proceed", "halt"):
            raise MCPError("decision must be 'proceed' or 'halt'")

        session, mgr = self._get_active_session(self._resolve_audit_log())

        pending = session.checkpoint.decisions.get("pending_decisions", {})
        if not isinstance(pending, dict):
            pending = {}

        proposal = {
            "type": "adjudicate",
            "validator_id": validator_id,
            "decision": decision,
            "justification": justification,
            "proposed_by": "agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        existing = pending.get(task_id)
        if self._unchanged_proposal(existing, proposal):
            proposal = existing
        else:
            pending[task_id] = proposal
        mgr.update_decision(session.session_id, "pending_decisions", pending)

        return {
            "status": "pending",
            "task_id": task_id,
            "instruction": f"Run: snodo authorize {task_id}",
            "proposal": proposal,
        }

    def handle_propose_set_model(self, arguments: Dict[str, Any]) -> dict:
        """Store a set_model proposal in pending_decisions.

        Args:
            arguments: task_id, proposed_model, scope, justification.

        Returns:
            ``{"status": "pending", "task_id": ..., "instruction": "..."}``
        """
        task_id = arguments.get("task_id", "")
        proposed_model = arguments.get("proposed_model", "")
        scope = arguments.get("scope", "")
        justification = arguments.get("justification", "")

        from snodo.mcp.server import MCPError

        if not task_id:
            raise MCPError("propose_set_model requires task_id")
        if not proposed_model:
            raise MCPError("propose_set_model requires proposed_model")
        if not scope:
            raise MCPError("propose_set_model requires scope")

        session, mgr = self._get_active_session(self._resolve_audit_log())

        pending = session.checkpoint.decisions.get("pending_decisions", {})
        if not isinstance(pending, dict):
            pending = {}

        proposal = {
            "type": "set_model",
            "proposed_model": proposed_model,
            "scope": scope,
            "justification": justification,
            "proposed_by": "agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        existing = pending.get(task_id)
        if self._unchanged_proposal(existing, proposal):
            proposal = existing
        else:
            pending[task_id] = proposal
        mgr.update_decision(session.session_id, "pending_decisions", pending)

        return {
            "status": "pending",
            "task_id": task_id,
            "instruction": f"Run: snodo authorize {task_id}",
            "proposal": proposal,
        }

    def handle_propose_protocol_edit(self, arguments: Dict[str, Any]) -> dict:
        """Store a protocol edit proposal under the reserved key ``protocol``.

        The handler never reads or writes the protocol file: the operator
        previews and applies the stored edits later with the named command.

        Args:
            arguments: edits, etag, justification, optional evidence_refs.

        Returns:
            ``{"status": "pending", "instruction": "...", "proposal": ...}``
        """
        edits = arguments.get("edits")
        etag = arguments.get("etag")
        justification = arguments.get("justification")

        from snodo.mcp.server import MCPError

        if not isinstance(edits, list) or not edits or not all(
            isinstance(edit, dict) for edit in edits
        ):
            raise MCPError("propose_protocol_edit requires a non-empty list of edit objects")
        supported = ("validator_id", "type", "phase", "severity_cap", "tools", "criteria", "max_tool_turns")
        for edit in edits:
            if "validator_id" not in edit or "section" in edit:
                continue
            vid = edit["validator_id"]
            unsupported = set(edit) - set(supported)
            if unsupported:
                key = sorted(unsupported)[0]
                raise MCPError(f"validator {vid!r}: unsupported key {key!r}; supported keys: {', '.join(supported)}")
            value = edit.get("max_tool_turns")
            if value is not None and value != "" and (type(value) is not int or not 1 <= value <= 200):
                raise MCPError(f"validator {vid!r} field max_tool_turns must be an integer from 1 to 200")
        if not isinstance(etag, str) or not etag.strip():
            raise MCPError("propose_protocol_edit requires a non-empty etag")
        if not isinstance(justification, str) or not justification.strip():
            raise MCPError("propose_protocol_edit requires a non-empty justification")
        if arguments.get("evidence_refs") is not None:
            evidence_refs = arguments["evidence_refs"]
            if not isinstance(evidence_refs, list) or not all(
                isinstance(ref, str) for ref in evidence_refs
            ):
                raise MCPError("propose_protocol_edit evidence_refs must be a list of strings")
        else:
            evidence_refs = None

        session, mgr = self._get_active_session()

        pending = session.checkpoint.decisions.get("pending_decisions", {})
        if not isinstance(pending, dict):
            pending = {}

        proposal = {
            "type": PROTOCOL_EDIT_TYPE,
            "edits": edits,
            "etag": etag,
            "justification": justification,
            "proposed_by": "agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
        }
        if evidence_refs is not None:
            proposal["evidence_refs"] = evidence_refs
        pending[PROTOCOL_PROPOSAL_KEY] = proposal
        mgr.update_decision(session.session_id, "pending_decisions", pending)

        return {
            "status": "pending",
            "instruction": PROTOCOL_APPLY_INSTRUCTION,
            "proposal": proposal,
        }

    def tool_handlers(self) -> dict:
        return {
            "propose_adjudicate": self.handle_propose_adjudicate,
            "propose_set_model": self.handle_propose_set_model,
            "propose_protocol_edit": self.handle_propose_protocol_edit,
        }
