from types import SimpleNamespace

import pytest

from snodo.core.interfaces import ValidatorResult
from snodo.validators.llm_provider_errors import EmptyReplyError
from snodo.validators.llm_validator import LLMValidator


def _response(content):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=content), finish_reason=None,
    )])


def test_structured_empty_primary_uses_fallback_verdict():
    calls = []

    def primary(**kwargs):
        calls.append("primary")
        assert kwargs["response_format"] is ValidatorResult
        assert "tools" not in kwargs
        return _response(None)

    def fallback(**kwargs):
        calls.append("fallback")
        assert kwargs["response_format"] is ValidatorResult
        assert "tools" not in kwargs
        return _response(
            '{"validator_id":"model-id","severity":"pass","justification":"ok"}'
        )

    validator = LLMValidator(
        SimpleNamespace(validator_id="security", criteria=[]), primary,
        model="primary", alternatives=[("fallback", fallback)],
    )

    result = validator._call_llm_structured("judge")

    assert calls == ["primary", "fallback"]
    assert result.validator_id == "security"
    assert result.severity == "pass"
    assert result.justification == "ok"


def test_structured_all_empty_models_raise_empty_reply_error():
    calls = []

    def primary(**kwargs):
        calls.append("primary")
        return _response(None)

    def fallback(**kwargs):
        calls.append("fallback")
        return _response("")

    validator = LLMValidator(
        SimpleNamespace(validator_id="security", criteria=[]), primary,
        model="primary", alternatives=[("fallback", fallback)],
    )

    with pytest.raises(EmptyReplyError, match="model returned no text"):
        validator._call_llm_structured("judge")
    assert calls == ["primary", "fallback"]
