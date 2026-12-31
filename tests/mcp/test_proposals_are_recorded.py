"""Proposals to the person are recorded in the project audit log.

``propose_adjudicate`` and ``propose_set_model`` write one
``session_decision_updated`` event for ``pending_decisions``. A failed audit
write must not lose the proposal, a repeated identical proposal writes no
second event, and ``propose_protocol_edit`` writes no event.
"""

import json
from pathlib import Path

import pytest

from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.session import SessionManager
from snodo.mcp.decision_handlers import DecisionToolHandler


def _seed_project(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    snodo = path / ".snodo"
    snodo.mkdir()
    (snodo / "project.json").write_text(json.dumps({
        "id": "github.com/test/proposals-recorded",
        "project.id": "github.com/test/proposals-recorded",
        "scope": "remote",
    }))
    return path


@pytest.fixture
def project(tmp_path):
    root = _seed_project(tmp_path / "project")
    SessionManager().create_session("producer", str(root))
    return root


def _decision_events(project: Path) -> list:
    path = project / ".snodo" / "audit.log"
    if not path.exists():
        return []
    log = AuditLog(str(path))
    return [
        event for event in log.get_history("session_decision_updated")
        if event.data.get("key") == "pending_decisions"
    ]


def _stored_pending(project: Path) -> dict:
    session = SessionManager().get_active_session("producer", str(project))
    assert session is not None
    return session.checkpoint.decisions.get("pending_decisions", {})


def test_adjudication_proposal_writes_one_event_with_the_new_entry(project):
    handler = DecisionToolHandler(str(project))

    result = handler.handle_propose_adjudicate({
        "task_id": "t1",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "reviewed and safe",
    })

    assert result["status"] == "pending"
    events = _decision_events(project)
    assert len(events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["value"] == {"t1": result["proposal"]}
    assert "removed" not in events[0].data
    assert _stored_pending(project)["t1"] == result["proposal"]


def test_set_model_proposal_writes_one_event_with_the_new_entry(project):
    handler = DecisionToolHandler(str(project))

    result = handler.handle_propose_set_model({
        "task_id": "t2",
        "proposed_model": "gpt-4o",
        "scope": "coder",
        "justification": "cheaper for this task",
    })

    assert result["status"] == "pending"
    events = _decision_events(project)
    assert len(events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["value"] == {"t2": result["proposal"]}
    assert _stored_pending(project)["t2"] == result["proposal"]


def test_same_adjudication_proposal_sent_again_writes_no_second_event(project):
    handler = DecisionToolHandler(str(project))
    arguments = {
        "task_id": "t1",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "reviewed and safe",
    }

    first = handler.handle_propose_adjudicate(arguments)
    second = handler.handle_propose_adjudicate(dict(arguments))

    assert second["status"] == "pending"
    assert second["proposal"] == first["proposal"]
    assert len(_decision_events(project)) == 1


def test_same_set_model_proposal_sent_again_writes_no_second_event(project):
    handler = DecisionToolHandler(str(project))
    arguments = {
        "task_id": "t2",
        "proposed_model": "gpt-4o",
        "scope": "coder",
        "justification": "cheaper for this task",
    }

    first = handler.handle_propose_set_model(arguments)
    second = handler.handle_propose_set_model(dict(arguments))

    assert second["status"] == "pending"
    assert second["proposal"] == first["proposal"]
    assert len(_decision_events(project)) == 1


def test_changed_proposal_writes_the_updated_entry(project):
    handler = DecisionToolHandler(str(project))
    handler.handle_propose_adjudicate({
        "task_id": "t1",
        "validator_id": "security",
        "decision": "halt",
        "justification": "too risky",
    })

    result = handler.handle_propose_adjudicate({
        "task_id": "t1",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "risk addressed",
    })

    events = _decision_events(project)
    assert len(events) == 2
    assert events[1].data["value"] == {"t1": result["proposal"]}
    assert _stored_pending(project)["t1"] == result["proposal"]


def test_proposal_is_kept_when_audit_log_cannot_be_written(project, monkeypatch):
    def fail_write(self, event):
        raise OSError("disk full")

    monkeypatch.setattr(AuditLog, "_append_to_disk", fail_write)
    handler = DecisionToolHandler(str(project))

    result = handler.handle_propose_adjudicate({
        "task_id": "t1",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "reviewed and safe",
    })

    assert result["status"] == "pending"
    assert _stored_pending(project)["t1"] == result["proposal"]
    assert _decision_events(project) == []


def test_proposed_protocol_change_writes_no_event(project):
    handler = DecisionToolHandler(str(project))
    handler.handle_propose_adjudicate({
        "task_id": "t1",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "reviewed and safe",
    })
    assert len(_decision_events(project)) == 1

    result = handler.handle_propose_protocol_edit({
        "edits": [{"validator_id": "security", "criteria": ["review auth"]}],
        "etag": "abc123",
        "justification": "Tighten the security validator",
    })

    assert result["status"] == "pending"
    assert len(_decision_events(project)) == 1
    assert _stored_pending(project)["protocol"]["etag"] == "abc123"
