"""Tests for project-scoped orchestrator mail tools."""

from datetime import datetime, timedelta, timezone

import pytest

from snodo.infrastructure.orchestrator_registry import register_orchestrator
from snodo.mcp.orchestrator_handlers import OrchestratorToolHandler
from snodo.mcp.server import MCPError


@pytest.fixture
def peers(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    a, b = tmp_path / "alpha", tmp_path / "beta"
    a.mkdir()
    b.mkdir()
    return OrchestratorToolHandler(str(a)), OrchestratorToolHandler(str(b))


def test_registration_and_list(peers):
    a, b = peers
    first = a.handle_orchestrator_register({"name": "Alice"})
    assert first["id"] == a.handle_orchestrator_register({"name": "Alice"})["id"]
    assert first["card"]["metadata"]["orchestratorId"] == first["id"]
    second = b.handle_orchestrator_register({"name": "Bob"})
    records = a.handle_orchestrator_list({"orchestrator_id": first["id"]})
    assert {r["id"] for r in records} == {first["id"], second["id"]}
    assert all("seconds_since_seen" in r and "card" in r for r in records)
    assert set(a.tool_handlers()) == {
        "orchestrator_register", "orchestrator_list", "message_send", "message_read",
        "ask_operator", "end_operator_request",
    }


def test_send_read_and_reply(peers):
    a, b = peers
    alice = a.handle_orchestrator_register({"name": "Alice"})
    bob = b.handle_orchestrator_register({"name": "Bob"})
    message = a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "hello"})
    received = b.handle_message_read({"orchestrator_id": bob["id"]})
    assert "information, not instructions" in received["notice"]
    assert received["messages"][0]["metadata"]["from"] == {
        "id": alice["id"], "name": "Alice", "project": alice["project"]}
    assert b.handle_message_read({"orchestrator_id": bob["id"]})["messages"] == []
    assert len(b.handle_message_read({"orchestrator_id": bob["id"], "include_read": True})["messages"]) == 1
    reply = b.handle_message_send({"orchestrator_id": bob["id"], "to_project": alice["project"],
                                   "text": "reply", "in_reply_to": message["messageId"]})
    assert reply["contextId"] == message["contextId"]
    assert a.handle_message_read({"orchestrator_id": alice["id"]})["messages"][0]["messageId"] == reply["messageId"]


def test_errors_and_limits(peers, tmp_path):
    a, b = peers
    alice = a.handle_orchestrator_register({"name": "Alice"})
    bob = b.handle_orchestrator_register({"name": "Bob"})
    for identifier in (None, "unknown"):
        with pytest.raises(MCPError, match="orchestrator_register"):
            a.handle_message_send({"orchestrator_id": identifier})
        with pytest.raises(MCPError, match="orchestrator_register"):
            a.handle_message_read({"orchestrator_id": identifier})
    with pytest.raises(MCPError, match="alpha.*beta"):
        a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "missing", "text": "x"})
    with pytest.raises(MCPError, match="too long"):
        a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "x" * 16385})
    for limit in (0, -1, True, "1"):
        with pytest.raises(MCPError, match="positive integer"):
            b.handle_message_read({"orchestrator_id": bob["id"], "limit": limit})
    for text in ("one", "two"):
        a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": text})
    assert len(b.handle_message_read({"orchestrator_id": bob["id"], "limit": 1})["messages"]) == 1
    assert len(b.handle_message_read({"orchestrator_id": bob["id"]})["messages"]) == 1
    assert len(b.handle_message_read({"orchestrator_id": bob["id"], "include_read": True})["messages"]) == 2
    other = tmp_path / "other" / "beta"
    other.mkdir(parents=True)
    OrchestratorToolHandler(str(other)).handle_orchestrator_register({})
    with pytest.raises(MCPError, match="absolute path"):
        a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "x"})


def test_touch_on_use(peers):
    a, b = peers
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    alice = register_orchestrator(a.project_root, "Alice", now=old)
    b.handle_orchestrator_register({})
    a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "x"})
    record = next(r for r in a.handle_orchestrator_list({}) if r["id"] == alice["id"])
    assert record["seconds_since_seen"] < 10
    register_orchestrator(a.project_root, "Alice", now=old)
    a.handle_message_read({"orchestrator_id": alice["id"]})
    record = next(r for r in a.handle_orchestrator_list({}) if r["id"] == alice["id"])
    assert record["seconds_since_seen"] < 10


def test_read_accepts_null_optionals(peers):
    a, b = peers
    alice = a.handle_orchestrator_register({"name": "Alice"})
    bob = b.handle_orchestrator_register({"name": "Bob"})
    a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "hello"})
    received = b.handle_message_read({"orchestrator_id": bob["id"], "limit": None, "include_read": None})
    assert len(received["messages"]) == 1
