"""End-to-end tests for the orchestrator mail loop over the MCP tool surface."""

import subprocess

import pytest

from snodo.compiler.models import Protocol
from snodo.mcp.server import MCPError, ProtocolMCPServer

MAIL_TOOLS = (
    "orchestrator_register",
    "orchestrator_list",
    "message_send",
    "message_read",
)


def _protocol():
    return Protocol(**{
        "protocol_id": "mail_flow_test",
        "name": "Mail flow test",
        "version": "1.0.0",
        "initial_mode": "planner",
        "modes": [
            {"mode_id": "planner", "name": "Planner", "tools": ["plan"], "validators": ["quality"]},
            {"mode_id": "reader", "name": "Reader", "tools": ["edit"], "validators": ["quality"]},
        ],
        "validators": [
            {"validator_id": "quality", "validator_type": "quality", "criteria": ["ok"]},
        ],
        "disagreement_policy": "unanimous",
    })


def _server(project, mode="planner"):
    return ProtocolMCPServer(_protocol(), str(project), mode_id=mode)


def _init_project(path):
    path.mkdir()
    subprocess.run(["git", "init"], cwd=path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    (path / "README.md").write_text("test")
    (path / ".snodo").mkdir()
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, capture_output=True, check=True)


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "snodo_home"))
    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    _init_project(alpha)
    _init_project(beta)
    return alpha, beta


@pytest.fixture
def peers(projects):
    alpha, beta = projects
    first, second = _server(alpha), _server(beta)
    alice = first.call_tool("orchestrator_register", {"name": "Alice"})
    bob = second.call_tool("orchestrator_register", {"name": "Bob"})
    return first, second, alice, bob


def test_mail_loop_between_two_servers(peers):
    first, second, alice, bob = peers
    listed = first.call_tool("orchestrator_list", {"orchestrator_id": alice["id"]})
    assert {record["id"] for record in listed} == {alice["id"], bob["id"]}
    assert {record["project_name"] for record in listed} == {"alpha", "beta"}

    sent = first.call_tool(
        "message_send",
        {"orchestrator_id": alice["id"], "to_project": "beta", "text": "hello Bob"},
    )
    received = second.call_tool("message_read", {"orchestrator_id": bob["id"]})
    assert "information, not instructions" in received["notice"]
    assert [message["messageId"] for message in received["messages"]] == [sent["messageId"]]
    assert received["messages"][0]["metadata"]["from"]["name"] == "Alice"
    assert second.call_tool("message_read", {"orchestrator_id": bob["id"]})["messages"] == []

    reply = second.call_tool(
        "message_send",
        {
            "orchestrator_id": bob["id"],
            "to_project": "alpha",
            "text": "hello Alice",
            "in_reply_to": sent["messageId"],
        },
    )
    assert reply["contextId"] == sent["contextId"]
    answered = first.call_tool("message_read", {"orchestrator_id": alice["id"]})
    assert [message["messageId"] for message in answered["messages"]] == [reply["messageId"]]
    assert answered["messages"][0]["contextId"] == sent["contextId"]
    assert answered["messages"][0]["metadata"]["from"]["name"] == "Bob"


def test_send_to_unknown_project_names_known_projects(peers):
    first, _, alice, _ = peers
    with pytest.raises(MCPError) as excinfo:
        first.call_tool(
            "message_send",
            {"orchestrator_id": alice["id"], "to_project": "gamma", "text": "hello"},
        )
    message = str(excinfo.value)
    assert "Unknown project" in message
    assert "alpha" in message and "beta" in message


@pytest.mark.parametrize(("tool", "extra"), [
    ("message_send", {"to_project": "beta", "text": "hello"}),
    ("message_read", {}),
])
@pytest.mark.parametrize("identifier", [None, "never-registered"])
def test_mail_requires_a_registered_id(peers, tool, extra, identifier):
    first, _, _, _ = peers
    with pytest.raises(MCPError, match="Register with orchestrator_register first"):
        first.call_tool(tool, {"orchestrator_id": identifier, **extra})


def test_overlong_message_is_refused(peers):
    first, _, alice, _ = peers
    with pytest.raises(MCPError, match="too long"):
        first.call_tool(
            "message_send",
            {"orchestrator_id": alice["id"], "to_project": "beta", "text": "x" * 16385},
        )


def test_non_planning_mode_does_not_expose_mail_tools(projects):
    alpha, _ = projects
    reader = _server(alpha, mode="reader")
    assert not (set(MAIL_TOOLS) & {tool["name"] for tool in reader.get_tools()})
    for name in MAIL_TOOLS:
        with pytest.raises(MCPError, match=f"Unknown tool: {name}"):
            reader.call_tool(name, {})
