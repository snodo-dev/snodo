"""A silent validator model does not hold a check for long.

FILE: tests/engine/test_silent_validator_model.py

PROVES:
- A call that reaches ``llm.validator.timeout_seconds`` ends and the next
  fallback model is asked at once.
- With no other model to ask, a slow answer that arrives after the limit and
  before twice the limit is used.
- With no other model to ask, a silent model is asked once and the resulting
  error names how long the call waited.
- Other provider faults (``503``) are still retried as before.
- The setting defaults to ``300``, loads from config, and a non-positive or
  non-numeric value is refused with the setting's name.
"""

import json
import threading
import time
from types import SimpleNamespace

import pytest
import yaml

from snodo.compiler.models import DisagreementPolicy, Mode, Protocol, Validator
from snodo.core.interfaces import Task
from snodo.infrastructure.config import ConfigLoadError, load_llm_config
from snodo.validators.llm_validator import LLMValidator
from snodo.validators.runner import run_validators


@pytest.fixture(autouse=True)
def _use_plain_completion_path(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda model: False,
    )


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


def _validator():
    return Validator(
        validator_id="security",
        validator_type="security",
        criteria=["Check the change"],
    )


def _task():
    return Task(id="silent-model", spec="Implement the change")


def _silent_after(seconds=1.0):
    release = threading.Event()

    def completion(**kwargs):
        release.wait(seconds)
        return _response()

    return completion


def test_silent_first_model_switches_to_second_model_that_gives_verdict():
    calls = []

    def silent(**kwargs):
        calls.append("first")
        threading.Event().wait(1.0)
        return _response("blocker", "too late")

    def fallback(**kwargs):
        calls.append("second")
        return _response("pass", "the second model answered")

    validator = LLMValidator(
        _validator(), silent, model="first-model",
        alternatives=[("second-model", fallback)],
        timeout_seconds=0.05,
    )
    started = time.monotonic()
    result = validator.evaluate(_task())

    assert calls == ["first", "second"]
    assert result.error is False
    assert result.severity == "pass"
    assert result.justification == "the second model answered"
    assert time.monotonic() - started < 0.8


def test_slow_only_model_answer_after_limit_and_before_twice_limit_is_used():
    calls = []

    def slow(**kwargs):
        calls.append("only")
        time.sleep(0.22)
        return _response("pass", "slow but in time")

    validator = LLMValidator(
        _validator(), slow, model="only-model", timeout_seconds=0.15,
    )
    result = validator.evaluate(_task())

    assert calls == ["only"]
    assert result.error is False
    assert result.severity == "pass"
    assert result.justification == "slow but in time"


def test_silent_only_model_is_asked_once_and_message_names_the_wait():
    calls = []

    def silent(**kwargs):
        calls.append("only")
        threading.Event().wait(1.0)
        return _response()

    validator = LLMValidator(
        _validator(), silent, model="only-model", timeout_seconds=0.05,
    )
    started = time.monotonic()
    result = validator.evaluate(_task())
    elapsed = time.monotonic() - started

    assert calls == ["only"]
    assert result.error is True
    assert result.severity == "blocker"
    assert "timed out" in result.justification.lower()
    assert "0.05" in result.justification
    # The only model gets twice the limit, and it is not repeated.
    assert elapsed >= 0.08
    assert elapsed < 0.8


def test_503_fault_is_still_retried_as_before(monkeypatch):
    monkeypatch.setattr("snodo.validators.llm_validator.time.sleep", lambda _: None)
    calls = []

    class ServiceUnavailable(Exception):
        status_code = 503

    def flaky(**kwargs):
        calls.append("call")
        if len(calls) < 3:
            raise ServiceUnavailable("503 from provider")
        return _response("pass", "recovered")

    validator = LLMValidator(
        _validator(), flaky, model="flaky-model", timeout_seconds=0.2,
    )
    result = validator.evaluate(_task())

    assert calls == ["call", "call", "call"]
    assert result.error is False
    assert result.severity == "pass"
    assert result.justification == "recovered"


def test_timeout_seconds_defaults_to_300_and_loads_from_settings(tmp_path):
    assert load_llm_config(config_dir=tmp_path).validator.timeout_seconds == 300

    (tmp_path / "config.yml").write_text(
        "llm:\n  validator:\n    timeout_seconds: 42\n"
    )
    assert load_llm_config(config_dir=tmp_path).validator.timeout_seconds == 42


@pytest.mark.parametrize("value", [0, -1, "not-a-number", None, True])
def test_timeout_seconds_refuses_non_positive_value_naming_setting(tmp_path, value):
    (tmp_path / "config.yml").write_text(
        yaml.safe_dump({"llm": {"validator": {"timeout_seconds": value}}})
    )
    with pytest.raises(ConfigLoadError) as exc_info:
        load_llm_config(config_dir=tmp_path)
    assert "timeout_seconds" in str(exc_info.value)


def test_runner_applies_configured_timeout_to_validator_call(monkeypatch):
    monkeypatch.setattr("snodo.validators.llm_validator.time.sleep", lambda _: None)
    protocol = Protocol(
        protocol_id="silent-validator",
        name="Silent validator",
        version="1.0.0",
        modes=[Mode(
            mode_id="producer", name="Producer", tools=["edit"],
            validators=["security"],
        )],
        validators=[_validator()],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
    )
    calls = []

    def silent(**kwargs):
        calls.append("only")
        threading.Event().wait(1.0)
        return _response()

    results, _ = run_validators(
        protocol=protocol,
        validators=protocol.validators,
        task=_task(),
        phase="pre_execute",
        completion_fn=silent,
        default_model="only-model",
        validator_config=SimpleNamespace(
            max_tokens=100,
            max_tool_turns=2,
            fallback=[],
            timeout_seconds=0.05,
        ),
        current_mode="producer",
    )

    assert calls == ["only"]
    assert results[0].error is True
    assert "timed out" in results[0].justification.lower()
    assert "0.05" in results[0].justification
