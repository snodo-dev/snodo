"""Tests for the shared allowlisted user-config projection."""

from __future__ import annotations

import json
from pathlib import Path

from snodo import config_view
from snodo.config_view import get_config_view


def _write_config(tmp_path: Path, config_dir: Path, text: str = "") -> Path:
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "config.yml"
    path.write_text(text, encoding="utf-8")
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


def test_empty_config_returns_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(tmp_path, tmp_path, "{}\n")

    result = get_config_view()

    assert result == {
        "available": True,
        "model_selection": {"configured": False},
        "llm": {
            "coder": {
                "max_tool_turns": 6,
                "timeout_seconds": 1800,
                "silence_timeout_seconds": 600,
            },
            "validator": {"max_tool_turns": 6},
        },
    }


def test_missing_config_file_returns_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))

    result = get_config_view()

    assert result["available"] is True
    assert result["model_selection"] == {"configured": False}
    assert result["llm"]["coder"]["timeout_seconds"] == 1800


def test_configured_values_are_returned(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        """
model_selection:
  selector: jev
  objective: cost
  applied_to:
    - coder
    - validators
  scorer: shadow
llm:
  coder:
    max_tool_turns: 12
    timeout_seconds: 900
    silence_timeout_seconds: 120
  validator:
    max_tool_turns: 3
""",
    )

    result = get_config_view()

    assert result == {
        "available": True,
        "model_selection": {
            "configured": True,
            "selector": "jev",
            "objective": "cost",
            "applied_to": ["coder", "validators"],
            "scorer": "shadow",
            "model": None,
            "temperature": 0.0,
            "min_share": 0.0,
            "evidence_window_hours": 3,
        },
        "llm": {
            "coder": {
                "max_tool_turns": 12,
                "timeout_seconds": 900,
                "silence_timeout_seconds": 120,
            },
            "validator": {"max_tool_turns": 3},
        },
    }


def test_configured_model_selection_fills_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(tmp_path, tmp_path, "model_selection:\n  selector: jev\n")

    result = get_config_view()

    assert result["model_selection"] == {
        "configured": True,
        "selector": "jev",
        "objective": "balanced",
        "applied_to": [],
        "scorer": "off",
        "model": None,
        "temperature": 0.0,
        "min_share": 0.0,
        "evidence_window_hours": 3,
    }


def test_secrets_are_never_projected(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    secrets = {
        "provider_key": "sk-provider-secret-value",
        "provider_ref": "command:pass show provider-secret",
        "credential_key": "credential-secret-value",
        "credential_ref": "env:JIRA_SECRET_TOKEN",
        "cloud_token": "cloud-token-secret-value",
        "cloud_url": "https://cloud-secret.example.invalid",
        "tunnel_url": "https://tunnel-secret.example.invalid",
        "notification_url": "https://hooks.secret.example.invalid/abc123",
        "notification_address": "alerts-secret@example.invalid",
        "integration_site": "https://tracker-secret.example.invalid/org",
        "account_id": "account-secret-123",
    }
    forbidden_keys = {
        "providers",
        "credentials",
        "cloud",
        "notifications",
        "targets",
        "url",
        "api_key",
        "api_key_env",
        "api_key_ref",
        "base_url",
        "models_endpoint",
        "api_url",
        "tunnel_api_url",
        "account_id",
        "integrations",
        "integrations_file",
        "site",
        "user",
    }
    _write_config(
        tmp_path,
        tmp_path,
        f"""
model_selection:
  selector: jev
  objective: quality
  applied_to: [coder]
  scorer: off
llm:
  coder:
    max_tool_turns: 8
  validator:
    max_tool_turns: 4
providers:
  openai:
    api_key: {secrets["provider_key"]}
    api_key_ref: "{secrets["provider_ref"]}"
    base_url: "{secrets["cloud_url"]}"
    models_endpoint: "{secrets["cloud_url"]}/models"
    account_id: {secrets["account_id"]}
  custom:
    api_key_env: CUSTOM_SECRET_ENV
    api_key_ref: "{secrets["credential_ref"]}"
credentials:
  jira:
    user: {secrets["notification_address"]}
    api_key: {secrets["credential_key"]}
    api_key_ref: "{secrets["credential_ref"]}"
cloud:
  api_key: {secrets["cloud_token"]}
  api_url: "{secrets["cloud_url"]}"
  tunnel_api_url: "{secrets["tunnel_url"]}"
notifications:
  targets:
    - url: "{secrets["notification_url"]}"
      address: {secrets["notification_address"]}
integrations:
  site: "{secrets["integration_site"]}"
integrations_file: {secrets["integration_site"]}/tools.yml
""",
    )

    result = get_config_view()
    walked = list(_walk(result))
    keys = [item for item in walked if isinstance(item, str)]
    serialized = json.dumps(result)

    for value in secrets.values():
        assert value not in serialized
        assert all(value not in str(item) for item in walked)
    for key in forbidden_keys:
        assert key not in result
        assert key not in keys
    assert "CUSTOM_SECRET_ENV" not in serialized


def test_invalid_yaml_returns_generic_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        "providers:\n  openai:\n    api_key: secret-leak-value\n  bad: [unclosed\n",
    )

    result = get_config_view()

    assert result == {
        "available": False,
        "reason": config_view.CONFIG_UNAVAILABLE_REASON,
    }
    assert "secret-leak-value" not in json.dumps(result)
    assert "unclosed" not in json.dumps(result)


def test_invalid_model_selection_returns_generic_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        """
model_selection:
  selector: not-a-selector
  objective: secret-leaky-value
""",
    )

    result = get_config_view()

    assert result == {
        "available": False,
        "reason": config_view.CONFIG_UNAVAILABLE_REASON,
    }
    assert "secret-leaky-value" not in json.dumps(result)


def test_invalid_llm_section_returns_generic_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        """
llm:
  coder:
    max_tool_turns: nope-secret-value
""",
    )

    result = get_config_view()

    assert result == {
        "available": False,
        "reason": config_view.CONFIG_UNAVAILABLE_REASON,
    }
    assert "nope-secret-value" not in json.dumps(result)


def test_unreadable_config_returns_generic_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))

    def fail_load(self):
        raise OSError("cannot read /secret/path/token-value")

    monkeypatch.setattr(config_view.ConfigManager, "load", fail_load)

    result = get_config_view()

    assert result == {
        "available": False,
        "reason": config_view.CONFIG_UNAVAILABLE_REASON,
    }
    assert "secret" not in json.dumps(result).lower()
    assert "cannot read" not in json.dumps(result)


def test_result_contains_only_allowlisted_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        """
model_selection:
  selector: jev
  objective: speed
  applied_to: [acceptance]
  scorer: shadow
llm:
  coder:
    max_tool_turns: 9
    timeout_seconds: 600
    silence_timeout_seconds: 60
  validator:
    max_tool_turns: 2
""",
    )

    result = get_config_view()

    assert set(result) == {"available", "model_selection", "llm"}
    assert set(result["model_selection"]) == {
        "configured",
        "selector",
        "objective",
        "applied_to",
        "scorer",
        "model",
        "temperature",
        "min_share",
        "evidence_window_hours",
    }
    assert set(result["llm"]) == {"coder", "validator"}
    assert set(result["llm"]["coder"]) == {
        "max_tool_turns",
        "timeout_seconds",
        "silence_timeout_seconds",
    }
    assert set(result["llm"]["validator"]) == {"max_tool_turns"}


def test_model_selection_evidence_and_sampling_values_are_projected(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        """
model_selection:
  selector: jev
  temperature: 1.25
  min_share: 0.2
  evidence_window_hours: 48
""",
    )

    result = get_config_view()

    selection = result["model_selection"]
    assert selection["configured"] is True
    assert selection["temperature"] == 1.25
    assert selection["min_share"] == 0.2
    assert selection["evidence_window_hours"] == 48


def test_model_selection_model_is_projected_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(
        tmp_path,
        tmp_path,
        """
model_selection:
  selector: jev
  model: ocgo/jev-1.16
""",
    )

    result = get_config_view()

    assert result["model_selection"]["model"] == "ocgo/jev-1.16"


def test_model_selection_model_is_unset_when_omitted(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    _write_config(tmp_path, tmp_path, "model_selection:\n  selector: jev\n")

    result = get_config_view()

    assert result["model_selection"]["model"] is None
