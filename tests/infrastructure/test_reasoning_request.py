"""Tests for shared reasoning-effort request parameters."""

from unittest.mock import patch

import pytest

from snodo.infrastructure import reasoning_request
from snodo.infrastructure.reasoning_request import request_parameters


@pytest.fixture(autouse=True)
def clear_reasoning_warnings():
    reasoning_request._warned_models.clear()
    yield
    reasoning_request._warned_models.clear()


def test_request_without_effort_is_empty_and_does_not_query_litellm(capsys):
    with patch("litellm.utils.get_supported_openai_params") as supported:
        assert request_parameters("openai/gpt-4o", None) == {}

    supported.assert_not_called()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high", "max"])
def test_every_supported_effort_level_is_passed_unchanged(effort):
    with patch(
        "litellm.utils.get_supported_openai_params",
        return_value=["reasoning_effort"],
    ) as supported:
        assert request_parameters("openai/o3", effort) == {
            "reasoning_effort": effort
        }

    supported.assert_called_once_with("openai/o3")


def test_unsupported_model_is_omitted_and_warns_once_per_model(capsys):
    with patch("litellm.utils.get_supported_openai_params", return_value=[]):
        assert request_parameters("unsupported/one", "low") == {}
        assert request_parameters("unsupported/one", "high") == {}
        assert request_parameters("unsupported/two", "medium") == {}

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "Model unsupported/one does not support reasoning effort; sending the request without it.",
        "Model unsupported/two does not support reasoning effort; sending the request without it.",
    ]
