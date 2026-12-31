"""A server refusal without a verdict asks the next validator model."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.validators.context import ValidatorContext
from snodo.validators.llm_validator import LLMValidator


class StatusRefusal(Exception):
    def __init__(self, status_code, message="server refused"):
        super().__init__(message)
        self.status_code = status_code


@pytest.fixture(autouse=True)
def _use_plain_completion_path(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: False,
    )


def _validator(tools=None):
    return Validator(
        validator_id="security",
        validator_type="security",
        criteria=["Check the change"],
        tools=tools or [],
    )


def _task():
    return Task(id="task-1", spec="Implement the change")


def _response(severity="pass", justification="ok"):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(
                content=json.dumps({
                    "severity": severity,
                    "justification": justification,
                }),
                tool_calls=None,
            ),
            finish_reason="stop",
        )]
    )


def _tool_call(name, arguments, call_id="call-1"):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def _tool_response(tool_calls):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=None, tool_calls=tool_calls),
            finish_reason="tool_calls",
        )]
    )


def test_400_on_first_turn_switches_to_second_model_that_gives_verdict():
    calls, switches = [], []

    def primary(**kwargs):
        calls.append("primary")
        raise StatusRefusal(400, "prefill memory guard rejected this prompt")

    def fallback(**kwargs):
        calls.append("fallback")
        return _response("pass", "second model answered")

    validator = LLMValidator(
        _validator(), primary, model="primary",
        alternatives=[("fallback", fallback)],
        on_model_switch=lambda *args: switches.append(args),
    )
    result = validator.evaluate(_task())

    assert calls == ["primary", "fallback"]
    assert result.error is False
    assert result.severity == "pass"
    assert result.justification == "second model answered"
    assert switches == [("primary", "fallback", "StatusRefusal (HTTP 400)")]


def test_400_on_third_tool_turn_switches_to_second_model_that_gives_verdict():
    calls, switches = [], []

    def primary(**kwargs):
        calls.append("primary")
        if len(calls) == 1:
            return _tool_response([_tool_call("read_file", {"path": "a.py"}, "read-1")])
        if len(calls) == 2:
            return _tool_response([_tool_call("read_file", {"path": "b.py"}, "read-2")])
        raise StatusRefusal(400, "prefill memory guard rejected this prompt")

    def fallback(**kwargs):
        calls.append("fallback")
        return _tool_response([_tool_call(
            "submit_verdict",
            {"task_id": "task-1", "severity": "pass", "justification": "second model answered"},
            "verdict-1",
        )])

    workspace = MagicMock()
    workspace.project_root = None
    workspace.read_file.return_value = "file contents"
    context = ValidatorContext(
        task=_task(), completion_fn=primary, model="primary",
        workspace_mcp=workspace, git_mcp=MagicMock(), phase="post_execute",
        max_tool_turns=5, max_tokens=100,
    )
    validator = LLMValidator(
        _validator(["read_file"]), primary, model="primary",
        alternatives=[("fallback", fallback)],
        on_model_switch=lambda *args: switches.append(args),
    )
    result = validator.evaluate(context)

    assert calls == ["primary", "primary", "primary", "fallback"]
    assert result.error is False
    assert result.severity == "pass"
    assert result.justification == "second model answered"
    assert switches == [("primary", "fallback", "StatusRefusal (HTTP 400)")]


@pytest.mark.parametrize("status", [401, 404])
def test_401_and_404_refusals_switch_to_second_model(status):
    calls, switches = [], []

    def primary(**kwargs):
        calls.append("primary")
        raise StatusRefusal(status, "http://secret.internal/v1 key=sk-secret-value")

    def fallback(**kwargs):
        calls.append("fallback")
        return _response("pass", "second model answered")

    validator = LLMValidator(
        _validator(), primary, model="primary",
        alternatives=[("fallback", fallback)],
        on_model_switch=lambda *args: switches.append(args),
    )
    result = validator.evaluate(_task())

    assert calls == ["primary", "fallback"]
    assert result.error is False
    assert result.severity == "pass"
    assert switches == [("primary", "fallback", f"StatusRefusal (HTTP {status})")]
    assert "sk-secret-value" not in repr(switches)
    assert "secret.internal" not in repr(switches)


def test_every_model_refuses_and_message_names_each_model_and_reason():
    calls = []

    def primary(**kwargs):
        calls.append("primary")
        raise StatusRefusal(400, "https://secret.internal/path key=sk-first-secret")

    def fallback(**kwargs):
        calls.append("fallback")
        raise StatusRefusal(401, "key=sk-second-secret")

    validator = LLMValidator(
        _validator(), primary, model="primary",
        alternatives=[("fallback", fallback)],
    )
    result = validator.evaluate(_task())

    assert calls == ["primary", "fallback"]
    assert result.error is True
    assert result.severity == "blocker"
    assert "primary" in result.justification
    assert "fallback" in result.justification
    assert "StatusRefusal (HTTP 400)" in result.justification
    assert "StatusRefusal (HTTP 401)" in result.justification
    assert "sk-first-secret" not in result.justification
    assert "sk-second-secret" not in result.justification
    assert "secret.internal" not in result.justification


@pytest.mark.parametrize(
    "payload",
    [
        {"severity": "warn", "justification": "minor concern"},
        {"severity": "unusable", "justification": "not a supported severity"},
    ],
)
def test_warning_or_unusable_verdict_is_final_and_second_model_is_not_asked(payload):
    calls = []

    def primary(**kwargs):
        calls.append("primary")
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps(payload),
                    tool_calls=None,
                ),
                finish_reason="stop",
            )]
        )

    def fallback(**kwargs):
        calls.append("fallback")
        return _response("pass", "should not run")

    validator = LLMValidator(
        _validator(), primary, model="primary",
        alternatives=[("fallback", fallback)],
    )
    result = validator.evaluate(_task())

    assert calls == ["primary"]
    assert result.error is False
    assert result.severity == "warn"
