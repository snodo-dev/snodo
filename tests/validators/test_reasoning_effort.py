from types import SimpleNamespace
from unittest.mock import patch

import pytest

from snodo.infrastructure import reasoning_request
from snodo.validators.reasoning_effort import provider_request_params, resolve_reasoning_effort
from snodo.validators.verdict_cache import compute_verdict_question, question_key


@pytest.fixture(autouse=True)
def clear_reasoning_warnings():
    reasoning_request._warned_models.clear()
    yield
    reasoning_request._warned_models.clear()


def test_resolution_prefers_validator_then_global_and_unset():
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort="low"), "high") == "low"
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort=None), "high") == "high"
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort=None), None) is None


@pytest.mark.parametrize("level", ["none", "low", "medium", "high", "max"])
def test_resolution_accepts_every_supported_level(level):
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort=level), None) == level


def test_unset_effort_returns_nothing_without_resolving_or_querying():
    with (
        patch("snodo.validators.reasoning_effort.ConfigManager.resolve_litellm_model") as resolve,
        patch("litellm.utils.get_supported_openai_params") as supported,
    ):
        assert provider_request_params("openai/gpt-4o", None) == {}

    resolve.assert_not_called()
    supported.assert_not_called()


def test_custom_provider_alias_is_resolved_before_litellm_support_check():
    with (
        patch(
            "snodo.validators.reasoning_effort.ConfigManager.resolve_litellm_model",
            return_value="openai/mistral5-nano",
        ) as resolve,
        patch(
            "litellm.utils.get_supported_openai_params",
            return_value=["reasoning_effort"],
        ) as supported,
    ):
        assert provider_request_params("m5/mistral5-nano", "low") == {
            "reasoning_effort": "low"
        }

    resolve.assert_called_once_with("m5/mistral5-nano")
    supported.assert_called_once_with("openai/mistral5-nano")


def test_unsupported_route_sends_nothing():
    with (
        patch(
            "snodo.validators.reasoning_effort.ConfigManager.resolve_litellm_model",
            side_effect=lambda model: model,
        ),
        patch("litellm.utils.get_supported_openai_params", return_value=[]),
    ):
        assert provider_request_params("unsupported/route", "low") == {}


def test_supported_route_builds_reasoning_effort_request_parameter():
    with (
        patch(
            "snodo.validators.reasoning_effort.ConfigManager.resolve_litellm_model",
            side_effect=lambda model: model,
        ),
        patch(
            "litellm.utils.get_supported_openai_params",
            return_value=["reasoning_effort"],
        ),
    ):
        assert provider_request_params("openai/o3", "low") == {
            "reasoning_effort": "low"
        }


def test_reasoning_effort_cache_identity_is_optional():
    args = dict(
        validator_id="v", validator_type="llm", criteria=["c"], tools=[], model="m",
        protocol_id="p", protocol_version="1", mode_id="mode", phase="pre_execute",
        subject="s", max_tokens=10, max_tool_turns=2,
    )
    old = compute_verdict_question(**args)
    assert compute_verdict_question(**args, reasoning_effort=None) == old
    low = compute_verdict_question(**args, reasoning_effort="low")
    high = compute_verdict_question(**args, reasoning_effort="high")
    assert question_key(low) != question_key(high)
