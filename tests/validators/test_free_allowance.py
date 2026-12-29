"""A used-up free allowance stops the validator without a retry."""

import json
from types import SimpleNamespace

import pytest
from litellm.exceptions import RateLimitError

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.infrastructure.free_allowance import (
    free_allowance_of,
    is_free_allowance_error,
)
from snodo.validators import attempt_retry
from snodo.validators.attempt_retry import retry_once
from snodo.validators.llm_provider_errors import _is_transient_error
from snodo.validators.llm_validator import LLMValidator

MESSAGE = (
    "You have used today's free allowance. It renews at 00:00 UTC. "
    "You can go on with your own provider key at any time."
)
RENEWS_AT = "2026-12-30T00:00:00Z"


def _body(kind="free_allowance_reached"):
    return {
        "type": kind,
        "code": 429,
        "message": MESSAGE,
        "renews_at": RENEWS_AT,
    }


def _allowance_error(kind="free_allowance_reached", body=_body()):
    return RateLimitError(
        message="provider answered 429",
        model="provider-a",
        llm_provider="test",
        response=None,
        body=body,
    )


def _response(severity="pass", justification="ok"):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=json.dumps({
            "severity": severity, "justification": justification,
        })),
        finish_reason=None,
    )])


def _validator():
    return Validator(
        validator_id="security",
        validator_type="security",
        criteria=["Check the task"],
    )


def _task():
    return Task(id="task_1", spec="Implement the feature")


@pytest.mark.parametrize(
    "kind", ["free_allowance_reached", "free_allowance_paused"],
)
def test_both_structured_types_are_recognised(kind):
    error = _allowance_error(kind, _body(kind))

    allowance = free_allowance_of(error)

    assert allowance is not None
    assert allowance.error_type == kind
    assert allowance.message == MESSAGE
    assert allowance.renews_at == RENEWS_AT
    assert is_free_allowance_error(error)
    assert not _is_transient_error(error)


def test_only_the_structured_type_is_trusted():
    same_words = RateLimitError(
        message=MESSAGE,
        model="provider-a",
        llm_provider="test",
        response=None,
        body={"type": "rate_limit", "code": 429, "message": MESSAGE},
    )
    assert free_allowance_of(same_words) is None
    assert _is_transient_error(same_words)


@pytest.mark.parametrize(
    "body",
    [
        None,
        "free_allowance_reached",
        ["free_allowance_reached"],
        {},
        {"type": "free_allowance_reached"},
        {"type": "free_allowance_reached", "message": MESSAGE},
        {"type": "free_allowance_reached", "message": 3, "renews_at": RENEWS_AT},
        {"type": "free_allowance_paused", "message": MESSAGE, "renews_at": 3},
    ],
)
def test_missing_or_unexpected_bodies_are_not_recognised(body):
    error = _allowance_error(body=body)

    assert free_allowance_of(error) is None
    assert not is_free_allowance_error(error)
    assert _is_transient_error(error)


def test_error_without_a_body_attribute_is_not_recognised():
    assert free_allowance_of(Exception(MESSAGE)) is None
    assert not is_free_allowance_error(Exception(MESSAGE))


def test_unreadable_body_never_raises():
    class BrokenBody(Exception):
        @property
        def body(self):
            raise RuntimeError("no body")

    assert free_allowance_of(BrokenBody(MESSAGE)) is None


def test_one_model_makes_exactly_one_call_and_reports_provider_message(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: False,
    )
    sleeps = []
    monkeypatch.setattr(
        "snodo.validators.llm_validator.time.sleep", sleeps.append,
    )
    calls = []

    def completion(**kwargs):
        calls.append(1)
        raise _allowance_error()

    result = LLMValidator(_validator(), completion, model="provider-a").evaluate(_task())

    assert calls == [1]
    assert sleeps == []
    assert result.error is True
    assert result.severity == "blocker"
    assert MESSAGE in result.justification


def test_structured_path_also_makes_only_one_call(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: True,
    )
    calls = []

    def completion(**kwargs):
        calls.append(1)
        raise _allowance_error()

    result = LLMValidator(_validator(), completion, model="provider-a").evaluate(_task())

    assert calls == [1]
    assert result.error is True
    assert result.severity == "blocker"
    assert MESSAGE in result.justification


def test_two_models_switch_to_the_second_and_it_gives_the_verdict(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: False,
    )
    calls = []
    switches = []

    def first(**kwargs):
        calls.append("primary")
        raise _allowance_error()

    def second(**kwargs):
        calls.append("fallback")
        return _response("pass", "checked")

    validator = LLMValidator(
        _validator(), first, model="primary",
        alternatives=[("fallback", second)],
        on_model_switch=lambda *args: switches.append(args),
    )
    result = validator.evaluate(_task())

    assert calls == ["primary", "fallback"]
    assert result.error is False
    assert result.severity == "pass"
    assert switches == [("primary", "fallback", "RateLimitError")]


def test_retry_once_does_not_run_the_validator_again(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: False,
    )
    monkeypatch.setattr(attempt_retry, "sleep", lambda _: pytest.fail("slept"))
    first = LLMValidator(
        _validator(), lambda **kwargs: (_ for _ in ()).throw(_allowance_error()),
        model="provider-a",
    ).evaluate(_task())
    reruns = []

    result = retry_once(
        first,
        lambda: reruns.append(1) or _response("pass", "should not run"),
        "security",
        None,
    )

    assert result is first
    assert reruns == []


def test_plain_429_is_still_retried(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: False,
    )
    sleeps = []
    monkeypatch.setattr(
        "snodo.validators.llm_validator.time.sleep", sleeps.append,
    )
    plain_429 = RateLimitError(
        message="slow down", model="provider-a", llm_provider="test",
        response=None,
    )
    calls = []

    def completion(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise plain_429
        return _response("pass", "ok")

    result = LLMValidator(
        _validator(), completion, model="provider-a",
    ).evaluate(_task())

    assert calls == [1, 1]
    assert len(sleeps) == 1
    assert result.error is False
    assert result.severity == "pass"
