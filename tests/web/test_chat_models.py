"""Tests for the read-only chat model candidates from the coder configuration."""

from __future__ import annotations

import json
from pathlib import Path

from snodo.web.chat_models import get_chat_models


def _write_config(root: Path, text: str) -> None:
    (root / "config.yml").write_text(text, encoding="utf-8")


def test_only_opencode_cli_entries_with_provider_and_model_are_listed(
    tmp_path: Path,
) -> None:
    _write_config(
        tmp_path,
        """
llm:
  coder:
    model: opencode-cli/anthropic/claude-sonnet-4-5
    models:
      - opencode-cli/openrouter/anthropic/claude-sonnet-4-5
      - litellm/gpt-4o-mini
      - opencode-cli/deepseek/deepseek-chat
      - opencode-cli/only-provider
      - opencode-cli//missing-provider
      - opencode-cli/provider/
      - agy/agent-model
""",
    )

    result = get_chat_models(tmp_path)

    assert result == {
        "models": [
            {
                "ref": "anthropic/claude-sonnet-4-5",
                "providerID": "anthropic",
                "modelID": "claude-sonnet-4-5",
            },
            {
                "ref": "openrouter/anthropic/claude-sonnet-4-5",
                "providerID": "openrouter",
                "modelID": "anthropic/claude-sonnet-4-5",
            },
            {
                "ref": "deepseek/deepseek-chat",
                "providerID": "deepseek",
                "modelID": "deepseek-chat",
            },
        ],
        "default": "anthropic/claude-sonnet-4-5",
    }


def test_default_is_first_even_when_it_also_appears_in_models(tmp_path: Path) -> None:
    _write_config(
        tmp_path,
        """
llm:
  coder:
    model: opencode-cli/opencode/gpt-6-luna
    models:
      - opencode-cli/other/second
      - opencode-cli/opencode/gpt-6-luna
""",
    )

    result = get_chat_models(tmp_path)

    assert result["default"] == "opencode/gpt-6-luna"
    assert result["models"] == [
        {
            "ref": "opencode/gpt-6-luna",
            "providerID": "opencode",
            "modelID": "gpt-6-luna",
        },
        {
            "ref": "other/second",
            "providerID": "other",
            "modelID": "second",
        },
    ]


def test_non_opencode_cli_default_gives_null_and_models_still_listed(
    tmp_path: Path,
) -> None:
    _write_config(
        tmp_path,
        """
llm:
  coder:
    model: litellm/gpt-4o
    models:
      - opencode-cli/provider/model
""",
    )

    assert get_chat_models(tmp_path) == {
        "models": [
            {
                "ref": "provider/model",
                "providerID": "provider",
                "modelID": "model",
            }
        ],
        "default": None,
    }


def test_duplicates_collapse_in_configuration_order_and_notes_carry_through(
    tmp_path: Path,
) -> None:
    _write_config(
        tmp_path,
        """
llm:
  coder:
    model: opencode-cli/p/default
    models:
      - opencode-cli/p/first
      - model: opencode-cli/p/default
        note: The default model
      - opencode-cli/p/second
      - model: opencode-cli/p/third
        note: Has slashes in the model name? no
      - opencode-cli/p/first
      - model: opencode-cli/p/third
        note: A second note that is ignored
      - model: opencode-cli/p/fourth
        note: Fourth model works best for long sessions
      - litellm/other/model
      - model: litellm/not-offered
        note: Not an opencode model
      - opencode-cli/p/fifth
""",
    )

    result = get_chat_models(tmp_path)

    assert result["default"] == "p/default"
    assert [item["ref"] for item in result["models"]] == [
        "p/default",
        "p/first",
        "p/second",
        "p/third",
        "p/fourth",
        "p/fifth",
    ]
    assert result["models"][0]["note"] == "The default model"
    assert "note" not in result["models"][1]
    assert result["models"][3]["note"] == "Has slashes in the model name? no"
    assert result["models"][4]["note"] == "Fourth model works best for long sessions"
    assert "note" not in result["models"][5]


def test_nested_model_names_keep_everything_after_the_first_slash(
    tmp_path: Path,
) -> None:
    _write_config(
        tmp_path,
        """
llm:
  coder:
    models:
      - opencode-cli/openrouter/anthropic/claude-sonnet-4-5
""",
    )

    assert get_chat_models(tmp_path) == {
        "models": [
            {
                "ref": "openrouter/anthropic/claude-sonnet-4-5",
                "providerID": "openrouter",
                "modelID": "anthropic/claude-sonnet-4-5",
            }
        ],
        "default": None,
    }


def test_missing_config_file_returns_empty_list_and_null_default(
    tmp_path: Path,
) -> None:
    assert not (tmp_path / "config.yml").exists()

    assert get_chat_models(tmp_path) == {"models": [], "default": None}


def test_invalid_yaml_returns_empty_without_exposing_error_or_path(
    tmp_path: Path,
) -> None:
    marker = "SENTINEL-CONFIG-FAILURE-TEXT"
    _write_config(tmp_path, f"llm: [unterminated {marker}\n")

    result = get_chat_models(tmp_path)

    assert result == {"models": [], "default": None}
    assert marker not in json.dumps(result)
    assert str(tmp_path) not in json.dumps(result)


def test_invalid_llm_config_returns_empty_without_exposing_error_or_path(
    tmp_path: Path,
) -> None:
    _write_config(
        tmp_path,
        """
llm:
  coder:
    model: opencode-cli/provider/model
    unknown_setting: true
""",
    )

    result = get_chat_models(tmp_path)

    assert result == {"models": [], "default": None}
    assert str(tmp_path) not in json.dumps(result)


def test_config_with_no_coder_entries_returns_empty(tmp_path: Path) -> None:
    _write_config(tmp_path, "llm:\n  coder: {}\n")

    assert get_chat_models(tmp_path) == {"models": [], "default": None}


def test_reading_candidates_does_not_modify_the_configuration(tmp_path: Path) -> None:
    text = "llm:\n  coder:\n    model: opencode-cli/provider/model\n"
    _write_config(tmp_path, text)
    before = sorted(p.name for p in tmp_path.iterdir())

    get_chat_models(tmp_path)

    assert (tmp_path / "config.yml").read_text(encoding="utf-8") == text
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_no_provider_credentials_are_returned(tmp_path: Path) -> None:
    secret = "sentinel-secret-key-98765"
    _write_config(
        tmp_path,
        f"""
providers:
  openai:
    api_key: {secret}
llm:
  coder:
    model: opencode-cli/provider/model
    models:
      - opencode-cli/provider/other
""",
    )

    result = get_chat_models(tmp_path)

    assert result == {
        "models": [
            {
                "ref": "provider/model",
                "providerID": "provider",
                "modelID": "model",
            },
            {
                "ref": "provider/other",
                "providerID": "provider",
                "modelID": "other",
            },
        ],
        "default": "provider/model",
    }
    assert secret not in json.dumps(result)
