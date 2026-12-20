"""Tests for the dashboard protocol proposal API and save consumption."""

from __future__ import annotations

import hashlib
from pathlib import Path

from starlette.testclient import TestClient

from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.state import ProjectState, write_state
from snodo.mcp.decision_handlers import PROTOCOL_EDIT_TYPE, PROTOCOL_PROPOSAL_KEY
from snodo.web.app import create_app
from snodo.web.projects import Project


def _protocol_text() -> str:
    return (
        Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml"
    ).read_text(encoding="utf-8")


def _proposal(etag: str, **overrides):
    proposal = {
        "type": PROTOCOL_EDIT_TYPE,
        "edits": [{"section": "execution", "field": "max_recovery_depth", "value": 5}],
        "etag": etag,
        "justification": "More recovery headroom after repeated halts.",
        "evidence_refs": ["t_123", "audit-42"],
        "proposed_by": "agent",
        "timestamp": "2026-12-20T10:00:00+00:00",
        "status": "pending",
    }
    proposal.update(overrides)
    return proposal


def _setup(tmp_path, monkeypatch, pending=None):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    project_root = tmp_path / "project"
    path = project_root / ".snodo" / "protocol.yml"
    path.parent.mkdir(parents=True)
    text = _protocol_text()
    path.write_text(text, encoding="utf-8")
    manager = SessionManager()
    session = manager.create_session("decide", str(project_root))
    write_state(
        str(project_root),
        ProjectState(
            current_mode="decide",
            active_session={"decide": session.session_id},
        ),
    )
    if pending is not None:
        manager.update_decision(session.session_id, "pending_decisions", pending)
    client = TestClient(
        create_app([Project("demo", project_root)]),
        base_url="http://localhost",
    )
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    return client, path, text, manager, session, etag


def _pending(manager, session):
    loaded = manager.load_session(session.session_id)
    return loaded.checkpoint.decisions.get("pending_decisions", {})


def test_proposal_api_returns_null_without_pending_proposal(tmp_path, monkeypatch):
    client, _path, _text, _manager, _session, _etag = _setup(tmp_path, monkeypatch)
    response = client.get("/api/protocol/proposal", params={"project": "demo"})
    assert response.status_code == 200
    assert response.json() is None
    assert client.head("/api/protocol/proposal", params={"project": "demo"}).status_code == 200


def test_proposal_api_returns_pending_proposal_with_stale_flag(tmp_path, monkeypatch):
    client, path, text, manager, session, etag = _setup(tmp_path, monkeypatch)
    proposal = _proposal(etag)
    manager.update_decision(
        session.session_id,
        "pending_decisions",
        {PROTOCOL_PROPOSAL_KEY: proposal},
    )
    response = client.get("/api/protocol/proposal", params={"project": "demo"})
    assert response.status_code == 200
    data = response.json()
    assert data == {
        "edits": proposal["edits"],
        "etag": etag,
        "justification": proposal["justification"],
        "evidence_refs": proposal["evidence_refs"],
        "proposed_by": "agent",
        "timestamp": proposal["timestamp"],
        "stale": False,
    }

    path.write_text(text + "\n# external change\n", encoding="utf-8")
    stale = client.get("/api/protocol/proposal", params={"project": "demo"}).json()
    assert stale["stale"] is True
    assert stale["edits"] == proposal["edits"]


def test_proposal_api_project_errors_and_methods(tmp_path, monkeypatch):
    client, _path, _text, _manager, _session, _etag = _setup(tmp_path, monkeypatch)
    missing = client.get("/api/protocol/proposal")
    assert missing.status_code == 400
    assert missing.json() == {"error": "Missing required query value: project."}
    unknown = client.get("/api/protocol/proposal", params={"project": "unknown"})
    assert unknown.status_code == 404
    assert unknown.json() == {"error": "Project not found."}
    assert client.post("/api/protocol/proposal", params={"project": "demo"}).status_code == 405
    assert client.get(
        "/api/protocol/proposal",
        params={"project": "demo"},
        headers={"host": "evil.example"},
    ).status_code == 400


def test_save_with_matching_timestamp_consumes_proposal(tmp_path, monkeypatch):
    client, path, text, manager, session, etag = _setup(tmp_path, monkeypatch)
    proposal = _proposal(etag)
    manager.update_decision(
        session.session_id,
        "pending_decisions",
        {PROTOCOL_PROPOSAL_KEY: proposal},
    )
    protocol = client.get("/api/protocol", params={"project": "demo"}).json()
    response = client.post(
        "/api/protocol/save",
        json={
            "project": "demo",
            "etag": etag,
            "edits": proposal["edits"],
            "page_token": protocol["page_token"],
            "timestamp": proposal["timestamp"],
        },
    )
    assert response.status_code == 200
    assert path.read_text(encoding="utf-8") != text
    assert response.json()["backup"].startswith("protocol.yml.bak-")
    assert PROTOCOL_PROPOSAL_KEY not in _pending(manager, session)
    assert client.get("/api/protocol/proposal", params={"project": "demo"}).json() is None


def test_save_after_proposal_replaced_leaves_it_in_place(tmp_path, monkeypatch):
    client, path, text, manager, session, etag = _setup(tmp_path, monkeypatch)
    original = _proposal(etag)
    replacement = _proposal(
        etag,
        timestamp="2026-12-20T11:00:00+00:00",
        justification="Replacement proposal.",
        edits=[{"section": "queue", "field": "parallel_runs", "value": 2}],
    )
    manager.update_decision(
        session.session_id,
        "pending_decisions",
        {PROTOCOL_PROPOSAL_KEY: replacement},
    )
    protocol = client.get("/api/protocol", params={"project": "demo"}).json()
    response = client.post(
        "/api/protocol/save",
        json={
            "project": "demo",
            "etag": etag,
            "edits": original["edits"],
            "page_token": protocol["page_token"],
            "timestamp": original["timestamp"],
        },
    )
    assert response.status_code == 200
    assert path.read_text(encoding="utf-8") != text
    assert _pending(manager, session)[PROTOCOL_PROPOSAL_KEY] == replacement
    remaining = client.get("/api/protocol/proposal", params={"project": "demo"}).json()
    assert remaining["timestamp"] == replacement["timestamp"]
    assert remaining["stale"] is True


def test_failed_save_does_not_consume_proposal(tmp_path, monkeypatch):
    client, path, text, manager, session, etag = _setup(tmp_path, monkeypatch)
    proposal = _proposal(etag)
    manager.update_decision(
        session.session_id,
        "pending_decisions",
        {PROTOCOL_PROPOSAL_KEY: proposal},
    )
    protocol = client.get("/api/protocol", params={"project": "demo"}).json()
    path.write_text(text + "\n# external change\n", encoding="utf-8")
    failed = client.post(
        "/api/protocol/save",
        json={
            "project": "demo",
            "etag": etag,
            "edits": proposal["edits"],
            "page_token": protocol["page_token"],
            "timestamp": proposal["timestamp"],
        },
    )
    assert failed.status_code == 409
    assert _pending(manager, session)[PROTOCOL_PROPOSAL_KEY] == proposal
    assert client.post(
        "/api/protocol/save",
        json={
            "project": "demo",
            "etag": etag,
            "edits": proposal["edits"],
            "page_token": "wrong",
            "timestamp": proposal["timestamp"],
        },
    ).status_code == 403
    assert _pending(manager, session)[PROTOCOL_PROPOSAL_KEY] == proposal
