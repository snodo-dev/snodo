"""Intent provenance references messages in the receiving project's mailbox."""

import json
from unittest.mock import Mock

import pytest

from snodo.infrastructure.intent_store import IntentError, IntentStore
from snodo.infrastructure.orchestrator_mailbox import get_message, send_message
from snodo.mcp.intent_handlers import IntentToolHandler
from snodo.mcp.server import MCPError
from snodo.mcp.tools import TOOL_REGISTRY


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    project.mkdir()
    audit = Mock()
    return project, audit, IntentToolHandler(str(project), audit_log=audit)


def test_known_message_is_recorded_and_remains_unread(setup):
    project, audit, handler = setup
    message = send_message(project, "Please do this", sender={"id": "orch_123", "name": "Sender", "project": "/sender"})
    message_id = message["messageId"]
    result = handler.handle_record_intent({"text": "Do it", "issue": "#1", "from_message": message_id})
    reference = {"message_id": message_id, "from_project": "/sender", "from_orchestrator": "orch_123"}
    assert result["from_message"] == reference
    assert handler.handle_get_intent({"intent_id": result["id"]})["from_message"] == reference
    assert handler.handle_list_intents({})[0]["from_message"] == reference
    assert get_message(project, message_id)["metadata"]["readAt"] is None
    audit.append_event.assert_called_once_with(
        "intent_recorded", {"intent_id": result["id"], "issue": "#1", "supersedes": None}
    )


def test_message_without_sender(setup):
    project, _, handler = setup
    message = send_message(project, "Anonymous")
    result = handler.handle_record_intent({"text": "Do it", "from_message": message["messageId"]})
    assert result["from_message"] == {"message_id": message["messageId"], "from_project": None, "from_orchestrator": None}


def test_unknown_or_other_project_message_rejected(setup, tmp_path):
    project, audit, handler = setup
    message = send_message(tmp_path / "other", "Not for this project")
    for message_id in (message["messageId"], "msg_000000000000"):
        with pytest.raises(MCPError, match="not found in this project's mailbox"):
            handler.handle_record_intent({"text": "Do it", "from_message": message_id})
    assert not (project / ".snodo" / "intents").exists()
    audit.append_event.assert_not_called()


def test_without_message_preserves_record_shape(setup):
    project, audit, handler = setup
    result = handler.handle_record_intent({"text": "Original"})
    assert set(result) == {"id", "text", "created_at", "issue", "supersedes"}
    assert json.loads((project / ".snodo" / "intents" / result["id"] / "intent.json").read_text()) == result
    audit.append_event.assert_called_once_with(
        "intent_recorded", {"intent_id": result["id"], "issue": None, "supersedes": None}
    )


def test_old_record_is_read_unchanged(setup):
    project, _, handler = setup
    directory = project / ".snodo" / "intents" / "int_123abc"
    directory.mkdir(parents=True)
    old = {"id": "int_123abc", "text": "Old", "created_at": "2020-01-01", "issue": None, "supersedes": None}
    (directory / "intent.json").write_text(json.dumps(old))
    assert handler.store.get(old["id"]) == old
    assert handler.handle_list_intents({}) == [old]
    assert handler.handle_get_intent({"intent_id": old["id"]}) == {**old, "plans": []}


@pytest.mark.parametrize("reference", [{}, {"message_id": "../msg_123"}, {"message_id": 1}, "msg_123"])
def test_store_rejects_malformed_message_ids(setup, reference):
    project, audit, _ = setup
    with pytest.raises(IntentError, match="Malformed message id"):
        IntentStore(project, audit).record("Text", from_message=reference)
    assert not (project / ".snodo" / "intents").exists()


def test_schema_includes_optional_message_id():
    schema = TOOL_REGISTRY["record_intent"]["inputSchema"]
    assert schema["properties"]["from_message"]["type"] == "string"
    assert "from_message" not in schema["required"]
