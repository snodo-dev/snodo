"""Tests for reading and consuming the pending protocol edit proposal."""

from __future__ import annotations

import copy

import pytest

from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.state import ProjectState, write_state
from snodo.mcp.decision_handlers import PROTOCOL_EDIT_TYPE, PROTOCOL_PROPOSAL_KEY
from snodo.protocol_proposal import (
    consume_protocol_proposal,
    read_protocol_proposal,
)


def _proposal(**overrides):
    proposal = {
        "type": PROTOCOL_EDIT_TYPE,
        "edits": [{"op": "replace", "path": "coder.model", "value": "m"}],
        "etag": "abc123",
        "justification": "better model",
        "proposed_by": "agent",
        "timestamp": "2026-12-20T10:00:00+00:00",
        "status": "pending",
    }
    proposal.update(overrides)
    return proposal


def _make_session(tmp_path, monkeypatch, pending=None, mode="decide"):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    project = tmp_path / "project"
    project.mkdir()
    manager = SessionManager()
    session = manager.create_session(mode, str(project))
    write_state(
        str(project),
        ProjectState(
            current_mode=mode,
            active_session={mode: session.session_id},
        ),
    )
    if pending is not None:
        manager.update_decision(
            session.session_id, "pending_decisions", pending
        )
    return str(project), manager, session


def _stored_pending(manager, session):
    loaded = manager.load_session(session.session_id)
    return loaded.checkpoint.decisions.get("pending_decisions", {})


def test_reads_stored_proposal_back(tmp_path, monkeypatch):
    proposal = _proposal()
    project, _manager, _session = _make_session(
        tmp_path, monkeypatch, {PROTOCOL_PROPOSAL_KEY: proposal}
    )

    assert read_protocol_proposal(project) == proposal


def test_returns_none_without_current_mode(tmp_path, monkeypatch):
    project, _manager, _session = _make_session(
        tmp_path, monkeypatch, {PROTOCOL_PROPOSAL_KEY: _proposal()}
    )
    write_state(project, ProjectState(current_mode=""))

    assert read_protocol_proposal(project) is None


def test_returns_none_without_active_session(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    project = tmp_path / "project"
    project.mkdir()
    write_state(project, ProjectState(current_mode="decide"))

    assert read_protocol_proposal(str(project)) is None


def test_returns_none_without_proposal_entry(tmp_path, monkeypatch):
    project, _manager, _session = _make_session(
        tmp_path,
        monkeypatch,
        {
            "t_other": {
                "type": "adjudicate",
                "validator_id": "security",
                "justification": "ok",
            }
        },
    )

    assert read_protocol_proposal(project) is None


def test_returns_none_for_wrong_proposal_type(tmp_path, monkeypatch):
    project, _manager, _session = _make_session(
        tmp_path,
        monkeypatch,
        {PROTOCOL_PROPOSAL_KEY: _proposal(type="adjudicate")},
    )

    assert read_protocol_proposal(project) is None


@pytest.mark.parametrize("field", ["edits", "etag", "justification"])
def test_returns_none_when_required_field_missing(tmp_path, monkeypatch, field):
    proposal = _proposal()
    del proposal[field]
    project, _manager, _session = _make_session(
        tmp_path, monkeypatch, {PROTOCOL_PROPOSAL_KEY: proposal}
    )

    assert read_protocol_proposal(project) is None


def test_returns_none_when_entry_is_not_a_dictionary(tmp_path, monkeypatch):
    project, _manager, _session = _make_session(
        tmp_path, monkeypatch, {PROTOCOL_PROPOSAL_KEY: "not-a-proposal"}
    )

    assert read_protocol_proposal(project) is None


def test_consume_removes_matching_proposal_and_keeps_other_entries(
    tmp_path, monkeypatch
):
    proposal = _proposal()
    task_entry = {
        "type": "adjudicate",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "reviewed",
    }
    project, manager, session = _make_session(
        tmp_path,
        monkeypatch,
        {PROTOCOL_PROPOSAL_KEY: proposal, "t_123": task_entry},
    )

    assert consume_protocol_proposal(project, proposal) is True

    pending = _stored_pending(manager, session)
    assert PROTOCOL_PROPOSAL_KEY not in pending
    assert pending == {"t_123": task_entry}
    assert read_protocol_proposal(project) is None


@pytest.mark.parametrize(
    "change",
    [
        {"timestamp": "2026-12-20T11:00:00+00:00"},
        {"etag": "different"},
        {"edits": [{"op": "replace", "path": "coder.model", "value": "n"}]},
    ],
)
def test_consume_does_not_remove_changed_proposal(
    tmp_path, monkeypatch, change
):
    proposal = _proposal()
    expected = copy.deepcopy(proposal)
    expected.update(change)
    project, manager, session = _make_session(
        tmp_path, monkeypatch, {PROTOCOL_PROPOSAL_KEY: proposal}
    )

    assert consume_protocol_proposal(project, expected) is False

    pending = _stored_pending(manager, session)
    assert pending[PROTOCOL_PROPOSAL_KEY] == proposal


def test_consume_returns_false_without_proposal(tmp_path, monkeypatch):
    project, _manager, _session = _make_session(tmp_path, monkeypatch, {})

    assert consume_protocol_proposal(project, _proposal()) is False
