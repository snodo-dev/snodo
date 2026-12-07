from types import SimpleNamespace
from unittest.mock import patch

from snodo.validators.reasoning_effort import provider_request_params, resolve_reasoning_effort
from snodo.validators.verdict_cache import compute_verdict_question, question_key


def test_resolution_prefers_validator_then_global_and_unset():
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort="low"), "high") == "low"
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort=None), "high") == "high"
    assert resolve_reasoning_effort(SimpleNamespace(reasoning_effort=None), None) is None


def test_unset_and_unsupported_routes_send_nothing():
    assert provider_request_params("openai/gpt-4o", None) == {}
    with patch("litellm.utils.get_supported_openai_params", return_value=[]):
        assert provider_request_params("unsupported/route", "low") == {}


def test_supported_route_builds_reasoning_effort_request_parameter():
    with patch("litellm.utils.get_supported_openai_params", return_value=["reasoning_effort"]):
        assert provider_request_params("openai/o3", "low") == {"reasoning_effort": "low"}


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
