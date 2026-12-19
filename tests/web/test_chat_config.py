"""Tests for the generated opencode configuration of the dashboard chat."""

from __future__ import annotations

import json

import pytest

from snodo.coders import opencode_cli_adapter
from snodo.web.chat_config import build_chat_config, chat_config_json


EXPECTED_COMMAND = ["snodo", "serve", "--mode", "producer"]
SECRET_LIKE_KEYS = (
    "secret",
    "token",
    "key",
    "password",
    "credential",
    "auth",
    "env",
    "apikey",
)


def _keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key).lower()
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _expected_config(root: str) -> dict:
    return {
        "mcp": {
            "servers": {
                "snodo": {
                    "type": "local",
                    "command": list(EXPECTED_COMMAND),
                    "cwd": root,
                    "codemode": False,
                    "timeout": {"execution": 1_800_000},
                    "environment": {"SNODO_CHAT_ASK": "1"},
                },
            },
        },
        "permission": {"edit": "deny", "bash": "ask", "question": "deny"},
        "tools": {"session_move": False, "worktree_create": False},
    }


def test_config_without_model_has_exact_keys_and_values(tmp_path) -> None:
    config = build_chat_config(tmp_path)

    assert config == _expected_config(str(tmp_path))
    assert "model" not in config


def test_config_with_model_adds_only_the_default_model(tmp_path) -> None:
    config = build_chat_config(tmp_path, "ollama-cloud/deepseek-v4-flash")

    assert config == {
        **_expected_config(str(tmp_path)),
        "model": "ollama-cloud/deepseek-v4-flash",
    }


@pytest.mark.parametrize("model", [None, ""])
def test_empty_or_missing_model_is_omitted(tmp_path, model) -> None:
    assert "model" not in build_chat_config(tmp_path, model)


def test_permissions_stay_denied_and_shell_stays_on_ask(tmp_path) -> None:
    for model in (None, "provider/model", "allow", "bash=allow"):
        config = build_chat_config(tmp_path, model)
        assert config["permission"]["edit"] == "deny"
        assert config["permission"]["bash"] == "ask"
        assert config["permission"]["question"] == "deny"


def test_confinement_values_come_from_the_shared_constant(tmp_path, monkeypatch) -> None:
    config = build_chat_config(tmp_path)

    assert config["tools"] == dict(opencode_cli_adapter.OPENCODE_TASK_CONFINEMENT["tools"])
    assert (
        config["permission"]["edit"]
        == opencode_cli_adapter.OPENCODE_TASK_CONFINEMENT["permission"]["edit"]
    )

    replacement = {
        "permission": {"edit": "deny"},
        "tools": {"session_move": False, "worktree_create": False, "extra": False},
    }
    monkeypatch.setattr(opencode_cli_adapter, "OPENCODE_TASK_CONFINEMENT", replacement)

    changed = build_chat_config(tmp_path)
    assert changed["tools"] == replacement["tools"]
    assert changed["permission"] == {"edit": "deny", "bash": "ask", "question": "deny"}


def test_mutating_a_result_does_not_change_later_results(tmp_path) -> None:
    first = build_chat_config(tmp_path, "provider/model")
    first["permission"]["edit"] = "allow"
    first["permission"]["bash"] = "allow"
    first["tools"]["session_move"] = True
    first["mcp"]["servers"]["snodo"]["command"].append("--extra")
    first["mcp"]["servers"]["snodo"]["cwd"] = "/somewhere/else"
    first["mcp"]["servers"]["snodo"]["environment"]["SNODO_CHAT_ASK"] = "0"
    first["mcp"]["servers"]["snodo"]["codemode"] = True
    first["mcp"]["servers"]["snodo"]["timeout"]["execution"] = 1
    first["model"] = "other/model"

    second = build_chat_config(tmp_path, "provider/model")

    assert second == {
        **_expected_config(str(tmp_path)),
        "model": "provider/model",
    }
    assert dict(opencode_cli_adapter.OPENCODE_TASK_CONFINEMENT["tools"]) == {
        "session_move": False,
        "worktree_create": False,
    }


def test_json_text_matches_the_mapping_with_and_without_model(tmp_path) -> None:
    for model in (None, "provider/model"):
        text = chat_config_json(tmp_path, model)
        assert json.loads(text) == build_chat_config(tmp_path, model)


def test_no_secret_like_keys_or_environment_values_appear(tmp_path, monkeypatch) -> None:
    sentinel = "sentinel-secret-value-12345"
    monkeypatch.setenv("SNODO_TEST_SECRET", sentinel)

    for model in (None, "provider/model"):
        config = build_chat_config(tmp_path, model)
        lowered = list(_keys(config))
        for term in SECRET_LIKE_KEYS:
            assert term not in lowered
        assert sentinel not in json.dumps(config)
        assert sentinel not in chat_config_json(tmp_path, model)


def test_only_the_caller_project_root_path_appears(tmp_path) -> None:
    relative_root = "relative/project"
    config = build_chat_config(relative_root)

    assert config["mcp"]["servers"]["snodo"]["cwd"] == relative_root
    assert str(tmp_path) not in json.dumps(config)


def test_snodo_entry_offers_named_tools_with_long_timeout_and_one_env(tmp_path) -> None:
    entry = build_chat_config(tmp_path)["mcp"]["servers"]["snodo"]

    assert entry["codemode"] is False
    assert entry["timeout"] == {"execution": 1_800_000}
    assert entry["environment"] == {"SNODO_CHAT_ASK": "1"}
    assert list(entry["environment"]) == ["SNODO_CHAT_ASK"]
    assert entry["command"] == EXPECTED_COMMAND
    assert entry["cwd"] == str(tmp_path)


def test_snodo_entry_keeps_permissions_while_offering_ordinary_tools(tmp_path) -> None:
    config = build_chat_config(tmp_path)

    assert config["mcp"]["servers"]["snodo"]["codemode"] is False
    assert config["permission"]["question"] == "deny"
    assert config["permission"]["bash"] == "ask"
