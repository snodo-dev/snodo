"""Tests for the declarative orchestrator mail tool specs."""

import subprocess
import sys

from snodo.mcp.orchestrator_tool_specs import (
    ORCHESTRATOR_TOOL_NAMES,
    ORCHESTRATOR_TOOL_SPECS,
)


def test_exactly_six_tools_and_names_match_keys():
    assert list(ORCHESTRATOR_TOOL_SPECS) == ORCHESTRATOR_TOOL_NAMES
    assert set(ORCHESTRATOR_TOOL_SPECS) == {
        "orchestrator_register",
        "orchestrator_list",
        "message_send",
        "message_read",
        "ask_operator",
        "end_operator_request",
    }


def test_every_spec_has_description_and_object_schema():
    for name, spec in ORCHESTRATOR_TOOL_SPECS.items():
        assert isinstance(spec["description"], str) and spec["description"].strip(), name
        schema = spec["inputSchema"]
        assert schema["type"] == "object"
        assert isinstance(schema.get("properties", {}), dict)
        assert set(spec) >= {"description", "inputSchema", "mcp", "method"}
        assert spec["mcp"] is None and spec["method"] is None


def test_orchestrator_register_schema_and_description():
    spec = ORCHESTRATOR_TOOL_SPECS["orchestrator_register"]
    props = spec["inputSchema"]["properties"]
    assert props["name"]["type"] == "string"
    assert spec["inputSchema"].get("required", []) == []
    assert "id" in spec["description"] and "seen" in spec["description"]


def test_orchestrator_list_schema():
    spec = ORCHESTRATOR_TOOL_SPECS["orchestrator_list"]
    props = spec["inputSchema"]["properties"]
    assert props["orchestrator_id"]["type"] == "string"
    assert spec["inputSchema"].get("required", []) == []


def test_message_send_schema_and_description():
    spec = ORCHESTRATOR_TOOL_SPECS["message_send"]
    schema = spec["inputSchema"]
    props = schema["properties"]
    assert set(schema["required"]) == {"orchestrator_id", "to_project", "text"}
    for field in ("orchestrator_id", "to_project", "text", "in_reply_to"):
        assert props[field]["type"] == "string"
    description = spec["description"].lower()
    assert "other agents" in description
    assert "not instructions from the operator" in description


def test_message_read_schema_and_description():
    spec = ORCHESTRATOR_TOOL_SPECS["message_read"]
    schema = spec["inputSchema"]
    props = schema["properties"]
    assert schema["required"] == ["orchestrator_id"]
    assert props["orchestrator_id"]["type"] == "string"
    assert props["include_read"]["type"] == "boolean"
    assert props["limit"]["type"] == "integer"
    assert props["limit"]["minimum"] == 1
    description = spec["description"].lower()
    assert "other agents" in description
    assert "not instructions from the operator" in description


def test_ask_operator_schema_and_description():
    spec = ORCHESTRATOR_TOOL_SPECS["ask_operator"]
    schema = spec["inputSchema"]
    props = schema["properties"]
    assert schema["required"] == ["orchestrator_id", "text"]
    for field in ("orchestrator_id", "text", "command", "plan", "task"):
        assert props[field]["type"] == "string"
    assert props["text"]["maxLength"] == 500
    assert props["command"]["maxLength"] == 300
    description = spec["description"].lower()
    assert "person" in description
    assert "one request for one thing" in description
    assert "end_operator_request" in description
    assert "snodo " in description


def test_end_operator_request_schema_and_description():
    spec = ORCHESTRATOR_TOOL_SPECS["end_operator_request"]
    schema = spec["inputSchema"]
    props = schema["properties"]
    assert schema["required"] == ["orchestrator_id", "request_id"]
    assert props["orchestrator_id"]["type"] == "string"
    assert props["request_id"]["type"] == "string"
    assert "done" in spec["description"].lower()


def test_module_imports_without_tools_registry():
    code = (
        "import sys\n"
        "import snodo.mcp.orchestrator_tool_specs\n"
        "assert 'snodo.mcp.tools' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
