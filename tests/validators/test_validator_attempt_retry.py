from types import SimpleNamespace

from snodo.validators import attempt_retry
from snodo.validators.attempt_retry import retry_once
from snodo.core.interfaces import ValidatorResult
from snodo.compiler.models import Validator
from snodo.validators import runner


def _result(error, text, severity="blocker"):
    return ValidatorResult(validator_id="judge", severity=severity,
                           justification=text, error=error)


def test_transient_provider_fault_retries_and_uses_pass(monkeypatch):
    calls, waits, progress = [], [], []
    monkeypatch.setattr(attempt_retry, "sleep", waits.append)
    first = _result(True, "LLM validation failed due to operational error (TimeoutError): upstream")
    passed = _result(False, "accepted", "pass")
    result = retry_once(first, lambda: calls.append(1) or passed, "judge", progress.append)
    assert result is passed
    assert calls == [1] and waits == [2.0]
    assert progress == ["    judge: operational error; trying once more"]
    assert "upstream" not in progress[0]


def test_second_error_is_returned_unchanged(monkeypatch):
    monkeypatch.setattr(attempt_retry, "sleep", lambda _: None)
    second = _result(True, "LLM tool-loop operational error (ConnectionError): second fault")
    assert retry_once(
        _result(True, "LLM validation failed due to operational error (TimeoutError): first"),
        lambda: second, "judge", None,
    ) is second


def test_deterministic_errors_do_not_retry():
    cases = [
        "Validator tool infrastructure unavailable: missing executor",
        "LLM validation failed due to operational error (BadRequestError): rejected",
        "wrong subject verdict subject mismatch",
        "No completion_fn available",
    ]
    for text in cases:
        calls = []
        result = _result(True, text)
        assert retry_once(result, lambda: calls.append(1), "judge", None) is result
        assert calls == []


def test_verdictless_run_retries_and_non_llm_error_does_not(monkeypatch):
    monkeypatch.setattr(attempt_retry, "sleep", lambda _: None)
    verdictless = _result(True, "Validator did not return a verdict after 2 turns")
    assert retry_once(verdictless, lambda: _result(False, "ok", "pass"), "judge", None).severity == "pass"

    calls = []
    monkeypatch.setattr(runner, "_evaluate_validator_once", lambda *args: calls.append(1) or _result(
        True, "LLM validation failed due to operational error (TimeoutError): no"))
    validator = Validator(validator_id="quality", validator_type="quality", criteria=["x"])
    result = runner._evaluate_validator(validator, SimpleNamespace(progress_callback=None), object())
    assert result.error is True
    assert calls == [1]
