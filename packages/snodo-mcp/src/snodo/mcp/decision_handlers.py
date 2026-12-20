"""Decision proposal tool handlers for the MCP server.

FILE: snodo/mcp/decision_handlers.py

Mirrors the ModelToolHandler / JobToolHandler pattern.  Stores unsigned
proposals in session checkpoint decisions so the human CLI path
('snodo authorize') can review and RS256-sign them.
"""

from datetime import datetime, timezone
from typing import Any, Dict

from snodo.infrastructure.state import read_state
from snodo.infrastructure.session import SessionManager
from snodo.protocols.capabilities import (
    PROTOCOL_APPLY_INSTRUCTION,
    PROTOCOL_EDIT_TYPE,
    PROTOCOL_PROPOSAL_KEY,
)


class DecisionToolHandler:
    """Handles propose_adjudicate, propose_set_model and propose_protocol_edit calls."""

    def __init__(self, project_root: str):
        self.project_root = project_root

    def _get_active_session(self) -> Any:
        project_root = self.project_root
        state = read_state(project_root)
        mode = state.current_mode or "producer"
        mgr = SessionManager()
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

        session, mgr = self._get_active_session()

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

        session, mgr = self._get_active_session()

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
