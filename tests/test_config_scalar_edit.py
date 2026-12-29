"""Tests for the allowlisted user-config scalar edit helper."""

from __future__ import annotations

import pytest
import yaml
from pydantic import ValidationError

from snodo.config_scalar_edit import (
    ALLOWED_PATHS,
    SCALAR_FIELDS,
    ConfigScalarEditError,
    apply_config_scalar_edits,
)
from snodo.infrastructure.config import CoderConfig, ValidatorConfig


FIXTURE = '''# top comment
model: "demo"
llm:
  coder:
    max_tool_turns: 6  # keep this
    # timeout note
    timeout_seconds: 1800
  validator:
    max_tool_turns: 4

# providers comment
providers:
  openai:
    api_key: sk-secret-provider-value
    base_url: https://secret-endpoint.invalid
'''


def test_allow_list_is_exactly_the_four_paths():
    assert SCALAR_FIELDS == {
        "llm.coder.max_tool_turns": (1, 200),
        "llm.coder.timeout_seconds": (1, None),
        "llm.coder.silence_timeout_seconds": (1, None),
        "llm.validator.max_tool_turns": (1, 200),
    }
    assert ALLOWED_PATHS == frozenset(SCALAR_FIELDS)
    assert len(ALLOWED_PATHS) == 4


def test_bounds_match_coder_and_validator_models():
    model_fields = {
        "llm.coder.max_tool_turns": (CoderConfig, "max_tool_turns"),
        "llm.coder.timeout_seconds": (CoderConfig, "timeout_seconds"),
        "llm.coder.silence_timeout_seconds": (CoderConfig, "silence_timeout_seconds"),
        "llm.validator.max_tool_turns": (ValidatorConfig, "max_tool_turns"),
    }
    assert set(model_fields) == set(SCALAR_FIELDS)
    for path, (model, field) in model_fields.items():
        minimum, maximum = SCALAR_FIELDS[path]
        model(**{field: minimum})
        with pytest.raises(ValidationError):
            model(**{field: minimum - 1})
        if maximum is not None:
            model(**{field: maximum})
            with pytest.raises(ValidationError):
                model(**{field: maximum + 1})
        else:
            expected_max = next(
                (meta.le for meta in model.model_fields[field].metadata if hasattr(meta, "le")),
                None,
            )
            assert expected_max == maximum


def test_empty_edits_return_input_unchanged():
    assert apply_config_scalar_edits(FIXTURE, []) == (FIXTURE, [])


def test_replace_keeps_inline_comment_and_reports_change():
    out, changes = apply_config_scalar_edits(
        FIXTURE, [{"path": "llm.coder.max_tool_turns", "value": 12}]
    )
    assert "    max_tool_turns: 12  # keep this\n" in out
    assert out.replace("max_tool_turns: 12  # keep this", "max_tool_turns: 6  # keep this") == FIXTURE
    assert changes == [
        {"path": "llm.coder.max_tool_turns", "before": 6, "after": 12}
    ]


def test_insert_absent_key_into_existing_role_after_last_key():
    out, changes = apply_config_scalar_edits(
        FIXTURE, [{"path": "llm.coder.silence_timeout_seconds", "value": 45}]
    )
    assert "    timeout_seconds: 1800\n    silence_timeout_seconds: 45\n  validator:\n" in out
    assert changes == [
        {
            "path": "llm.coder.silence_timeout_seconds",
            "before": None,
            "after": 45,
        }
    ]
    parsed = yaml.safe_load(out)
    assert parsed["llm"]["coder"]["silence_timeout_seconds"] == 45
    assert parsed["providers"]["openai"]["api_key"] == "sk-secret-provider-value"


def test_create_absent_role_under_existing_llm():
    text = "model: demo\nllm:\n  coder:\n    max_tool_turns: 6\n"
    out, changes = apply_config_scalar_edits(
        text, [{"path": "llm.validator.max_tool_turns", "value": 3}]
    )
    assert out == (
        "model: demo\nllm:\n  coder:\n    max_tool_turns: 6\n"
        "  validator:\n    max_tool_turns: 3\n"
    )
    assert changes == [
        {"path": "llm.validator.max_tool_turns", "before": None, "after": 3}
    ]


def test_create_absent_llm_section_at_end_with_blank_line():
    text = "model: demo\nproviders:\n  openai:\n    api_key: secret-value\n"
    out, changes = apply_config_scalar_edits(
        text, [{"path": "llm.coder.timeout_seconds", "value": 900}]
    )
    assert out == text + "\nllm:\n  coder:\n    timeout_seconds: 900\n"
    assert changes == [
        {"path": "llm.coder.timeout_seconds", "before": None, "after": 900}
    ]


def test_missing_empty_config_can_be_edited():
    out, changes = apply_config_scalar_edits(
        "", [{"path": "llm.coder.max_tool_turns", "value": 6}]
    )
    assert yaml.safe_load(out) == {"llm": {"coder": {"max_tool_turns": 6}}}
    assert changes == [
        {"path": "llm.coder.max_tool_turns", "before": None, "after": 6}
    ]


def test_newline_style_is_preserved():
    text = FIXTURE.replace("\n", "\r\n")
    out, _ = apply_config_scalar_edits(
        text,
        [
            {"path": "llm.coder.max_tool_turns", "value": 8},
            {"path": "llm.coder.silence_timeout_seconds", "value": 30},
        ],
    )
    assert "\r\n" in out and "\n" not in out.replace("\r\n", "")
    assert out.endswith("\r\n")

    no_tail = text.rstrip("\r\n")
    out2, _ = apply_config_scalar_edits(
        no_tail, [{"path": "llm.coder.max_tool_turns", "value": 8}]
    )
    assert "\r\n" in out2 and "\n" not in out2.replace("\r\n", "")
    assert not out2.endswith("\r\n")


def test_multiple_edits_in_one_call():
    out, changes = apply_config_scalar_edits(
        FIXTURE,
        [
            {"path": "llm.coder.max_tool_turns", "value": 10},
            {"path": "llm.validator.max_tool_turns", "value": 2},
            {"path": "llm.coder.silence_timeout_seconds", "value": 60},
        ],
    )
    parsed = yaml.safe_load(out)
    assert parsed["llm"]["coder"]["max_tool_turns"] == 10
    assert parsed["llm"]["validator"]["max_tool_turns"] == 2
    assert parsed["llm"]["coder"]["silence_timeout_seconds"] == 60
    assert [change["path"] for change in changes] == [
        "llm.coder.max_tool_turns",
        "llm.validator.max_tool_turns",
        "llm.coder.silence_timeout_seconds",
    ]


@pytest.mark.parametrize(
    "edit",
    [
        {"path": "llm.coder.model", "value": 1},
        {"path": "llm.coder.max_tokens", "value": 1},
        {"path": "providers.openai.base_url", "value": "https://evil.invalid"},
        {"path": "llm.coder.max_tool_turns", "value": 3, "extra": True},
        {"path": "llm.coder.max_tool_turns"},
        {"value": 3},
        "not-a-mapping",
        42,
    ],
)
def test_unknown_path_extra_missing_keys_and_non_mapping_are_refused(edit):
    with pytest.raises(ConfigScalarEditError):
        apply_config_scalar_edits(FIXTURE, [edit])


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("llm.coder.max_tool_turns", True),
        ("llm.coder.max_tool_turns", False),
        ("llm.coder.max_tool_turns", "3"),
        ("llm.coder.max_tool_turns", 3.0),
        ("llm.coder.max_tool_turns", None),
        ("llm.coder.timeout_seconds", True),
        ("llm.coder.timeout_seconds", None),
        ("llm.coder.silence_timeout_seconds", "60"),
        ("llm.validator.max_tool_turns", False),
    ],
)
def test_wrong_types_boolean_and_null_are_refused(path, value):
    with pytest.raises(ConfigScalarEditError):
        apply_config_scalar_edits(FIXTURE, [{"path": path, "value": value}])


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("llm.coder.max_tool_turns", 0),
        ("llm.coder.max_tool_turns", -1),
        ("llm.coder.max_tool_turns", 201),
        ("llm.validator.max_tool_turns", 0),
        ("llm.validator.max_tool_turns", 201),
        ("llm.coder.timeout_seconds", 0),
        ("llm.coder.timeout_seconds", -5),
        ("llm.coder.silence_timeout_seconds", 0),
        ("llm.coder.silence_timeout_seconds", -5),
    ],
)
def test_out_of_range_values_are_refused(path, value):
    with pytest.raises(ConfigScalarEditError):
        apply_config_scalar_edits(FIXTURE, [{"path": path, "value": value}])


@pytest.mark.parametrize(
    "text",
    [
        "llm: []\n",
    ],
)
def test_flow_style_non_mapping_section_is_refused(text):
    with pytest.raises(ConfigScalarEditError, match="flow style"):
        apply_config_scalar_edits(
            text, [{"path": "llm.coder.max_tool_turns", "value": 4}]
        )


@pytest.mark.parametrize(
    "text",
    [
        "llm:\n  coder: []\n",
    ],
)
def test_flow_style_non_mapping_role_is_refused(text):
    with pytest.raises(ConfigScalarEditError, match="flow style"):
        apply_config_scalar_edits(
            text, [{"path": "llm.coder.max_tool_turns", "value": 4}]
        )


def test_one_line_role_changes_and_additions_keep_list_and_comment():
    text = "llm:\n  coder: {max_tool_turns: 3, fallback: [a, b]}  # keep\n"
    out, changes = apply_config_scalar_edits(
        text,
        [
            {"path": "llm.coder.max_tool_turns", "value": 6},
            {"path": "llm.coder.timeout_seconds", "value": 900},
        ],
    )
    parsed = yaml.safe_load(out)
    assert parsed["llm"]["coder"]["max_tool_turns"] == 6
    assert parsed["llm"]["coder"]["timeout_seconds"] == 900
    assert parsed["llm"]["coder"]["fallback"] == ["a", "b"]
    assert "fallback: [a, b]" in out
    assert "# keep" in out
    assert [change["path"] for change in changes] == [
        "llm.coder.max_tool_turns",
        "llm.coder.timeout_seconds",
    ]


def test_nested_one_line_section_changes_and_additions_keep_list():
    text = "llm: {coder: {max_tool_turns: 3, fallback: [a, b]}}\n"
    out, _ = apply_config_scalar_edits(
        text,
        [
            {"path": "llm.coder.max_tool_turns", "value": 7},
            {"path": "llm.coder.silence_timeout_seconds", "value": 45},
        ],
    )
    parsed = yaml.safe_load(out)
    assert parsed["llm"]["coder"] == {
        "max_tool_turns": 7,
        "fallback": ["a", "b"],
        "silence_timeout_seconds": 45,
    }
    assert "fallback: [a, b]" in out


def test_one_line_section_adds_missing_role():
    text = "llm: {coder: {max_tool_turns: 3}}\n"
    out, _ = apply_config_scalar_edits(
        text, [{"path": "llm.validator.max_tool_turns", "value": 4}]
    )
    assert yaml.safe_load(out) == {
        "llm": {
            "coder": {"max_tool_turns": 3},
            "validator": {"max_tool_turns": 4},
        }
    }


def test_failed_read_back_names_setting_and_hides_content(monkeypatch):
    from snodo import config_scalar_edit as module

    real_load = yaml.safe_load

    def unreadable(text):
        if text == "llm:\n  coder: {max_tool_turns: 3}\n":
            return real_load(text)
        raise yaml.YAMLError("secret-value")

    monkeypatch.setattr(module.yaml, "safe_load", unreadable)
    with pytest.raises(ConfigScalarEditError) as error:
        apply_config_scalar_edits(
            "llm:\n  coder: {max_tool_turns: 3}\n",
            [{"path": "llm.coder.max_tool_turns", "value": 4}],
        )
    assert "llm.coder.max_tool_turns" in str(error.value)
    assert "secret-value" not in str(error.value)


def test_failed_value_check_names_setting_and_hides_content(monkeypatch):
    from snodo import config_scalar_edit as module

    real_load = yaml.safe_load

    def wrong_value(text):
        parsed = real_load(text)
        if parsed == {"llm": {"coder": {"max_tool_turns": 4}}}:
            return {"llm": {"coder": {"max_tool_turns": 5}}}
        return parsed

    monkeypatch.setattr(module.yaml, "safe_load", wrong_value)
    with pytest.raises(ConfigScalarEditError) as error:
        apply_config_scalar_edits(
            "llm:\n  coder: {max_tool_turns: 3}\n",
            [{"path": "llm.coder.max_tool_turns", "value": 4}],
        )
    assert "llm.coder.max_tool_turns" in str(error.value)
    assert "max_tool_turns" in str(error.value)


@pytest.mark.parametrize(
    "text",
    [
        "llm:\n  coder:\n    max_tool_turns: |\n      3\n",
        "llm:\n  coder:\n    max_tool_turns: >\n      3\n",
        "llm:\n  coder:\n    max_tool_turns:\n      3\n",
    ],
)
def test_multiline_key_value_is_refused(text):
    with pytest.raises(ConfigScalarEditError, match="spans several lines"):
        apply_config_scalar_edits(
            text, [{"path": "llm.coder.max_tool_turns", "value": 4}]
        )


@pytest.mark.parametrize(
    "text",
    [
        "llm:\n  coder:\n    max_tool_turns: [unclosed\n",
        "providers:\n  openai:\n    api_key: secret-yaml-value\n  bad: [unclosed\n",
        "- not\n- a mapping\n",
        "just a string\n",
        "null\n",
    ],
)
def test_invalid_yaml_and_non_mapping_roots_are_refused(text):
    with pytest.raises(ConfigScalarEditError) as error:
        apply_config_scalar_edits(
            text, [{"path": "llm.coder.max_tool_turns", "value": 4}]
        )
    assert "secret-yaml-value" not in str(error.value)
    assert "unclosed" not in str(error.value)


def test_unrelated_text_and_secrets_stay_byte_for_byte():
    out, _ = apply_config_scalar_edits(
        FIXTURE, [{"path": "llm.coder.max_tool_turns", "value": 20}]
    )
    old_lines = FIXTURE.splitlines(keepends=True)
    new_lines = out.splitlines(keepends=True)
    assert len(old_lines) == len(new_lines)
    differing = [i for i, (old, new) in enumerate(zip(old_lines, new_lines)) if old != new]
    assert differing == [4]
    assert "sk-secret-provider-value" in out
    assert "https://secret-endpoint.invalid" in out
    assert out.splitlines()[0] == "# top comment"


def test_error_messages_never_include_config_content():
    secret = "sk-never-in-an-error-value"
    text = (
        "llm:\n"
        "  coder:\n"
        f"    max_tool_turns: {secret}\n"
        "    timeout_seconds: 60\n"
    )
    for edit in (
        {"path": "llm.coder.max_tool_turns", "value": secret},
        {"path": secret, "value": 3},
    ):
        with pytest.raises(ConfigScalarEditError) as error:
            apply_config_scalar_edits(text, [edit])
        assert secret not in str(error.value)
    with pytest.raises(ConfigScalarEditError) as error:
        apply_config_scalar_edits(
            "llm:\n  coder:\n    max_tool_turns: |\n      " + secret + "\n",
            [{"path": "llm.coder.max_tool_turns", "value": 3}],
        )
    assert secret not in str(error.value)
