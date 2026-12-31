"""Tests for the ask_operator and end_operator_request MCP tools."""

import json
import subprocess

import pytest

from snodo.compiler.models import Protocol
from snodo.infrastructure.operator_requests import DECISION_KEY
from snodo.infrastructure.session import SessionManager
from snodo.mcp.orchestrator_handlers import OrchestratorToolHandler
from snodo.mcp.server import MCPError, ProtocolMCPServer


def _protocol():
    return Protocol(**{
        "protocol_id": "operator_request_test",
        "name": "Operator request test",
        "version": "1.0.0",
        "initial_mode": "planner",
        "modes": [
            {"mode_id": "planner", "name": "Planner", "tools": ["plan"], "validators": ["v"]},
            {"mode_id": "reader", "name": "Reader", "tools": ["edit"], "validators": ["v"]},
        ],
        "validators": [{"validator_id": "v", "validator_type": "quality", "criteria": ["ok"]}],
        "disagreement_policy": "unanimous",
    })


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(parents=True)
    (snodo_dir / "project.json").write_text(json.dumps({
        "id": "github.com/test/operator-request-tools",
        "project.id": "github.com/test/operator-request-tools",
        "scope": "remote",
    }))
    manager = SessionManager()
    session = manager.create_session("planner", str(project))
    handler = OrchestratorToolHandler(str(project))
    orchestrator = handler.handle_orchestrator_register({"name": "Alice"})
    return handler, manager, session, project, orchestrator


def test_ask_and_end_operator_request(setup):
    handler, manager, session, _, orchestrator = setup
    answer = handler.handle_ask_operator({
        "orchestrator_id": orchestrator["id"],
        "text": "Please cut the release.",
        "command": "snodo run --plan release",
        "plan": "release",
        "task": "cut-tag",
    })
    assert answer["id"].startswith("req_")
    assert answer["request_id"] == answer["id"]
    stored = manager.load_session(session.session_id).checkpoint.decisions[DECISION_KEY]
    assert stored[answer["id"]] == {
        "id": answer["id"],
        "text": "Please cut the release.",
        "asked_by": "Alice",
        "asked_at": answer["asked_at"],
        "command": "snodo run --plan release",
        "plan": "release",
        "task": "cut-tag",
    }
    ended = handler.handle_end_operator_request({
        "orchestrator_id": orchestrator["id"],
        "request_id": answer["id"],
    })
    assert ended["id"] == answer["id"]
    assert manager.load_session(
        session.session_id
    ).checkpoint.decisions[DECISION_KEY] == {}
    with pytest.raises(MCPError, match="Request not found"):
        handler.handle_end_operator_request({
            "orchestrator_id": orchestrator["id"],
            "request_id": answer["id"],
        })


def test_end_operator_request_finds_it_in_any_live_session_of_project(setup, tmp_path):
    handler, manager, session, project, orchestrator = setup
    answer = handler.handle_ask_operator({
        "orchestrator_id": orchestrator["id"],
        "text": "Please cut the release.",
    })
    newer = manager.create_session("planner", str(project))
    assert newer.session_id != session.session_id

    ended = handler.handle_end_operator_request({
        "orchestrator_id": orchestrator["id"],
        "request_id": answer["id"],
    })
    assert ended["id"] == answer["id"]
    assert manager.load_session(
        session.session_id
    ).checkpoint.decisions[DECISION_KEY] == {}

    other_project = tmp_path / "other-project"
    other_snodo = other_project / ".snodo"
    other_snodo.mkdir(parents=True)
    (other_snodo / "project.json").write_text(json.dumps({
        "id": "github.com/test/other-operator-request-tools",
        "project.id": "github.com/test/other-operator-request-tools",
        "scope": "remote",
    }))
    other_session = manager.create_session("planner", str(other_project))
    other_handler = OrchestratorToolHandler(str(other_project))
    other_orchestrator = other_handler.handle_orchestrator_register({"name": "Bob"})
    other_answer = other_handler.handle_ask_operator({
        "orchestrator_id": other_orchestrator["id"],
        "text": "Please do something else.",
    })

    with pytest.raises(MCPError, match="Request not found"):
        handler.handle_end_operator_request({
            "orchestrator_id": orchestrator["id"],
            "request_id": other_answer["id"],
        })
    assert other_answer["id"] in manager.load_session(
        other_session.session_id
    ).checkpoint.decisions[DECISION_KEY]
    with pytest.raises(MCPError, match="Request not found"):
        handler.handle_end_operator_request({
            "orchestrator_id": orchestrator["id"],
            "request_id": "req_unknown00000",
        })


def test_command_must_start_with_snodo(setup):
    handler, manager, session, _, orchestrator = setup
    with pytest.raises(MCPError, match="command must start with 'snodo '"):
        handler.handle_ask_operator({
            "orchestrator_id": orchestrator["id"],
            "text": "Please run this.",
            "command": "ls -la",
        })
    with pytest.raises(MCPError, match="text must be 1 to 500 characters"):
        handler.handle_ask_operator({
            "orchestrator_id": orchestrator["id"],
            "text": "   ",
        })
    assert manager.load_session(session.session_id).checkpoint.decisions == {}


@pytest.mark.parametrize("tool,arguments", [
    ("handle_ask_operator", {"text": "Please do this."}),
    ("handle_end_operator_request", {"request_id": "req_0123456789ab"}),
])
@pytest.mark.parametrize("identifier", [None, "never-registered"])
def test_unregistered_orchestrator_is_refused(setup, tool, arguments, identifier):
    handler, _, _, _, _ = setup
    with pytest.raises(MCPError, match="Register with orchestrator_register first"):
        getattr(handler, tool)({"orchestrator_id": identifier, **arguments})


def test_non_planning_mode_does_not_offer_request_tools(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init"], cwd=project, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=project, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=project, check=True)
    (project / "README.md").write_text("test")
    (project / ".snodo").mkdir()
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=project, capture_output=True, check=True)
    reader = ProtocolMCPServer(_protocol(), str(project), mode_id="reader")
    names = {tool["name"] for tool in reader.get_tools()}
    assert "ask_operator" not in names
    assert "end_operator_request" not in names
    for name in ("ask_operator", "end_operator_request"):
        with pytest.raises(MCPError, match=f"Unknown tool: {name}"):
            reader.call_tool(name, {})
    planner = ProtocolMCPServer(_protocol(), str(project), mode_id="planner")
    planner_names = {tool["name"] for tool in planner.get_tools()}
    assert {"ask_operator", "end_operator_request"} <= planner_names
