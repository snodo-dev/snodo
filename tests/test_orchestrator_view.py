"""Tests for the read-only orchestrator tool and launch description."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from snodo import orchestrator_view as module
from snodo.coders.opencode_cli_adapter import (
    OPENCODE_TASK_CONFINEMENT,
    OpenCodeCLI1Adapter,
    OpenCodeCLI2Adapter,
    OpenCodeCLIAdapter,
)
from snodo.mcp.tool_resolution import resolve_tool_names
from snodo.orchestrator_view import orchestrator_view
from snodo import paths as paths_module
from snodo.protocols import load_protocol

REPO_ROOT = Path(__file__).resolve().parents[1]
LABEL = (
    "Proposed and illustrative. ADR 068 is Proposed; snodo does not launch "
    "an orchestrator agent today."
)
ERROR = "Protocol file is invalid or unreadable."


def _valid_protocol():
    source = (REPO_ROOT / ".snodo" / "protocol.yml").read_text(encoding="utf-8")
    protocol = yaml.safe_load(source)
    producer = protocol["modes"][0]
    producer["concurrency"] = 1
    producer["validators"] = ["security", "architecture"]
    second = dict(producer)
    second.update(mode_id="reviewer", name="Reviewer", tools=["read"],
                  validators=["architecture"])
    protocol["modes"] = [producer, second]
    unused = dict(protocol["validators"][0])
    unused.update(validator_id="unused", criteria=["Not assigned to a mode"])
    protocol["validators"].append(unused)
    protocol["initial_mode"] = "producer"
    return yaml.safe_dump(protocol, sort_keys=False)


def _write_protocol(tmp_path, source):
    path = tmp_path / ".snodo" / "protocol.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)
    else:
        yield value


def _keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def test_valid_protocol_returns_label_mode_tools_and_launch(tmp_path):
    _write_protocol(tmp_path, _valid_protocol())
    result = orchestrator_view(tmp_path)

    assert set(result) == {"label", "mode", "tools", "launch"}
    assert result["label"] == LABEL
    assert result["mode"] == {"id": "producer", "found": True}

    protocol = load_protocol(tmp_path / ".snodo" / "protocol.yml")
    assert protocol is not None
    expected = resolve_tool_names(protocol, "producer")
    assert expected is not None
    assert [(tool["name"], tool["origin"]) for tool in result["tools"]] == expected
    assert all(set(tool) == {"name", "origin", "note"} for tool in result["tools"])
    notes = {tool["name"]: tool["note"] for tool in result["tools"]}
    assert "pre-execute" in notes["validate_task"]
    assert "single-use token" in notes["validate_task"]
    assert all(
        tool["note"] is None
        for tool in result["tools"]
        if tool["name"] != "validate_task"
    )

    launch = result["launch"]
    assert set(launch) == {
        "scope", "program", "commands", "confinement",
        "environment_variables", "notes",
    }
    assert launch["scope"] == "How a task coder is launched today; shown for reference."
    assert launch["program"] == "opencode"
    assert launch["environment_variables"] == ["OPENCODE_CONFIG_CONTENT"]
    assert launch["confinement"] == OPENCODE_TASK_CONFINEMENT
    assert launch["confinement"] == {
        "permission": {"edit": "deny"},
        "tools": {"session_move": False, "worktree_create": False},
    }
    assert any("no mcp server for opencode" in note.lower()
               for note in launch["notes"])


def test_launch_commands_equal_static_builders_with_placeholders(tmp_path):
    _write_protocol(tmp_path, _valid_protocol())
    commands = orchestrator_view(tmp_path)["launch"]["commands"]

    assert set(commands) == {"1", "2"}
    assert commands["1"] == OpenCodeCLI1Adapter.build_launch_argv(
        "<prompt>", "<project root>", "<model>"
    )
    assert commands["2"] == OpenCodeCLI2Adapter.build_launch_argv(
        "<prompt>", "<project root>", "<model>"
    )


def test_missing_mode_reports_not_found_and_empty_tools(tmp_path, monkeypatch):
    _write_protocol(tmp_path, _valid_protocol())
    protocol = load_protocol(tmp_path / ".snodo" / "protocol.yml")
    assert protocol is not None
    missing = protocol.model_copy(update={"initial_mode": "missing"})
    monkeypatch.setattr(module, "load_protocol", lambda _path: missing)

    result = orchestrator_view(tmp_path)
    assert result["mode"] == {"id": "missing", "found": False}
    assert result["tools"] == []


@pytest.mark.parametrize("source", ["protocol_id: [", "not: a valid protocol\n"])
def test_invalid_protocol_returns_only_generic_error(tmp_path, source):
    path = _write_protocol(tmp_path, source)
    result = orchestrator_view(tmp_path)
    assert result == {"error": ERROR}
    assert str(path) not in str(result)


def test_missing_and_unreadable_protocol_return_only_generic_error(tmp_path):
    assert orchestrator_view(tmp_path) == {"error": ERROR}

    (tmp_path / ".snodo" / "protocol.yml").mkdir(parents=True)
    assert orchestrator_view(tmp_path) == {"error": ERROR}


def test_starts_no_process_and_resolves_no_credentials(tmp_path, monkeypatch):
    _write_protocol(tmp_path, _valid_protocol())
    called = []

    def fail(name):
        def _fail(*args, **kwargs):
            called.append(name)
            raise AssertionError(f"{name} must not be called")
        return _fail

    import subprocess

    import snodo.coders.opencode_cli_adapter as adapter_module
    from snodo import config

    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, fail(f"subprocess.{name}"))
    monkeypatch.setattr(config.ConfigManager, "get_key_for_model",
                        fail("get_key_for_model"))
    monkeypatch.setattr(config.ConfigManager, "load", fail("ConfigManager.load"))
    for name in ("_subprocess_env", "_build_argv", "run_prompt", "implement"):
        monkeypatch.setattr(OpenCodeCLIAdapter, name, fail(name))
    monkeypatch.setattr(adapter_module, "ConfigManager", fail("ConfigManager"))
    monkeypatch.setattr(paths_module, "subprocess_env_for_coder", fail("env"))
    monkeypatch.setattr(paths_module, "subprocess_env_without_job_context",
                        fail("env"))

    result = orchestrator_view(tmp_path)
    assert result["mode"]["found"] is True
    assert called == []


def test_json_result_has_no_absolute_path_secrets_or_environment_values(
    tmp_path, monkeypatch
):
    env_values = {
        "SNODO_TEST_API_KEY": "sk-test-secret-value-123",
        "OPENCODE_CONFIG_CONTENT": '{"provider":{"apiKey":"cloud-secret-456"}}',
        "SNODO_TEST_SECRET": "another-secret-789",
    }
    for name, value in env_values.items():
        monkeypatch.setenv(name, value)
    _write_protocol(tmp_path, _valid_protocol())

    result = orchestrator_view(tmp_path)
    serialised = json.dumps(result)

    assert str(tmp_path) not in serialised
    assert not any(
        isinstance(value, str) and value.startswith("/")
        for value in _walk(result)
    )
    assert not any(
        any(part in key.lower() for part in ("key", "token", "secret"))
        for key in _keys(result)
    )
    for value in env_values.values():
        assert value not in serialised
