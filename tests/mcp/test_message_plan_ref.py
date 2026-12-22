"""Plan references in cross-project mailbox messages."""

import pytest

from snodo.infrastructure.orchestrator_mailbox import MailboxError, read_messages, send_message
from snodo.mcp.orchestrator_handlers import OrchestratorToolHandler
from snodo.mcp.orchestrator_tool_specs import ORCHESTRATOR_TOOL_SPECS
from snodo.mcp.server import MCPError


@pytest.fixture
def peers(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    a = OrchestratorToolHandler(str(tmp_path / "alpha"))
    b = OrchestratorToolHandler(str(tmp_path / "beta"))
    alice = a.handle_orchestrator_register({})
    bob = b.handle_orchestrator_register({})
    return a, b, alice, bob


@pytest.mark.parametrize("fields,reference", [
    ({"plan": "release-1"}, {"plan": "release-1", "task": None}),
    ({"plan": "release-1", "task": "task_2.3"}, {"plan": "release-1", "task": "task_2.3"}),
    ({}, None),
    ({"plan": "a" * 120, "task": "Z" * 120}, {"plan": "a" * 120, "task": "Z" * 120}),
])
def test_reference_round_trip(peers, fields, reference):
    a, b, alice, bob = peers
    sent = a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "hello", **fields})
    if reference is None:
        assert set(sent["metadata"]) == {"from", "toProject", "sentAt", "readAt", "inReplyTo"}
    else:
        assert sent["metadata"]["plan"] == reference
    assert read_messages(b.project_root, mark_read=False) == [sent]
    received = b.handle_message_read({"orchestrator_id": bob["id"]})["messages"][0]
    assert received["metadata"].get("plan") == reference
    assert received["messageId"] == sent["messageId"]
    assert read_messages(b.project_root, include_read=True, mark_read=False) == [received]


@pytest.mark.parametrize("value", ["", " ", "a b", "a/b", "é", "a\n", "a" * 121, 42, None])
@pytest.mark.parametrize("field", ["plan", "task"])
def test_invalid_handler_values(peers, field, value):
    a, b, alice, _ = peers
    fields = {"plan": "valid", field: value}
    with pytest.raises(MCPError, match=field):
        a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "hello", **fields})
    assert read_messages(b.project_root, mark_read=False) == []


def test_task_requires_plan(peers):
    a, _, alice, _ = peers
    with pytest.raises(MCPError, match="task.*plan"):
        a.handle_message_send({"orchestrator_id": alice["id"], "to_project": "beta", "text": "x", "task": "t"})


@pytest.mark.parametrize("reference", [{}, {"task": "x"}, {"plan": ""}, {"plan": "x", "task": "bad/"}, "x"])
def test_mailbox_rejects_invalid_reference(tmp_path, monkeypatch, reference):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    with pytest.raises(MailboxError):
        send_message(tmp_path / "project", "hello", plan=reference)
    assert read_messages(tmp_path / "project", mark_read=False) == []


def test_tool_schema():
    schema = ORCHESTRATOR_TOOL_SPECS["message_send"]["inputSchema"]
    for field in ("plan", "task"):
        assert schema["properties"][field]["type"] == "string"
        assert field not in schema["required"]
