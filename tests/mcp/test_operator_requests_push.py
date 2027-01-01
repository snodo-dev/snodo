"""Cloud passes follow successful operator request mutations only."""

from unittest.mock import Mock

import pytest

from snodo.infrastructure.operator_requests import add_request
from snodo.infrastructure.session import SessionManager
from snodo.mcp.orchestrator_handlers import OrchestratorToolHandler
from snodo.mcp.server import MCPError


@pytest.fixture
def setup_handler(tmp_path, monkeypatch):
    root = str(tmp_path / "project")
    manager = SessionManager(sessions_dir=tmp_path / "sessions")
    session = manager.create_session("producer", root)
    handler = OrchestratorToolHandler(root)
    monkeypatch.setattr(handler, "_caller", lambda args: {"name": "agent"})
    monkeypatch.setattr(handler, "_session", lambda: (manager, session))
    return handler, manager, session


@pytest.mark.parametrize("fail", [False, True])
def test_ask_starts_one_pass_after_success(setup_handler, monkeypatch, fail):
    handler, manager, session = setup_handler
    push = Mock(side_effect=RuntimeError("offline") if fail else None)
    monkeypatch.setattr("snodo.mcp.orchestrator_handlers.push_pending_events", push)
    result = handler.handle_ask_operator({"text": "Please help"})
    assert result["text"] == "Please help"
    assert result["request_id"] == result["id"]
    push.assert_called_once_with(handler.project_root)


def test_ask_refused_does_not_push(setup_handler, monkeypatch):
    handler, _, _ = setup_handler
    push = Mock()
    monkeypatch.setattr("snodo.mcp.orchestrator_handlers.push_pending_events", push)
    with pytest.raises(MCPError):
        handler.handle_ask_operator({"text": " "})
    push.assert_not_called()


@pytest.mark.parametrize("fail", [False, True])
def test_end_starts_one_pass_after_success(setup_handler, monkeypatch, fail):
    handler, manager, session = setup_handler
    record = add_request(manager, session.session_id, "Please help", "agent")
    push = Mock(side_effect=RuntimeError("offline") if fail else None)
    monkeypatch.setattr("snodo.mcp.orchestrator_handlers.push_pending_events", push)
    result = handler.handle_end_operator_request({"request_id": record["id"]})
    assert result["request_id"] == record["id"]
    push.assert_called_once_with(handler.project_root)


def test_end_refused_does_not_push(setup_handler, monkeypatch):
    handler, _, _ = setup_handler
    push = Mock()
    monkeypatch.setattr("snodo.mcp.orchestrator_handlers.push_pending_events", push)
    with pytest.raises(MCPError):
        handler.handle_end_operator_request({"request_id": "unknown"})
    push.assert_not_called()
