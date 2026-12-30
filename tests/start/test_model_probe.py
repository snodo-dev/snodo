"""Tests for trying one model without the terminal guide."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from snodo.start.model_probe import ProbeResult, _short_models, probe_model
from snodo.start.models_step import ModelChoice


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "snodo-home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    fake_home = tmp_path / "user-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    for variable in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "CLOUDFLARE_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


def test_probe_model_returns_an_answer_without_the_key(env):
    secret = "nvapi-answer-secret-123456"

    def completion(**kwargs):
        return SimpleNamespace(choices=[])

    result = probe_model(
        "nvidia/test-model",
        key=secret,
        timeout=2.0,
        completion_fn=completion,
    )

    assert isinstance(result, ProbeResult)
    assert result.model == "nvidia/test-model"
    assert result.answered is True
    assert result.got_answer is True
    assert result.timed_out is False
    assert result.refused_key is False
    assert result.reason == ""
    assert result.seconds is not None
    assert secret not in repr(result)


def test_probe_model_marks_a_refused_key_and_hides_it(env):
    secret = "sk-refused-secret-998877"

    def completion(**kwargs):
        raise RuntimeError(f"401 Unauthorized invalid api key {secret}")

    result = probe_model(
        "nvidia/test-model",
        key=secret,
        timeout=2.0,
        completion_fn=completion,
    )

    assert result.answered is False
    assert result.refused_key is True
    assert result.timed_out is False
    assert result.reason == "the key was refused"
    assert secret not in repr(result)


def test_probe_model_reports_a_timeout(env):
    def completion(**kwargs):
        raise TimeoutError("timed out")

    result = probe_model(
        "nvidia/test-model",
        timeout=2.0,
        completion_fn=completion,
    )

    assert result.answered is False
    assert result.timed_out is True
    assert result.reason == "too slow (no answer within 2 seconds)"


def test_probe_model_stops_waiting_at_the_timeout(env):
    def completion(**kwargs):
        time.sleep(0.15)
        return SimpleNamespace(choices=[])

    result = probe_model(
        "nvidia/test-model",
        timeout=0.02,
        completion_fn=completion,
    )

    assert result.answered is False
    assert result.timed_out is True
    assert result.got_answer is False
    assert result.reason == "too slow (no answer within 0.02 seconds)"


def test_probe_model_marks_a_model_closed_to_the_account(env):
    def completion(**kwargs):
        raise RuntimeError("404 Not found for account")

    result = probe_model(
        "nvidia/test-model",
        timeout=2.0,
        completion_fn=completion,
    )

    assert result.answered is False
    assert result.refused_key is False
    assert result.reason == "closed to this account"


def test_probe_model_hides_a_key_repeated_in_the_error_text(env):
    secret = "sk-error-text-secret-445566"

    def completion(**kwargs):
        raise RuntimeError(f"the provider said no and repeated {secret}")

    result = probe_model(
        "nvidia/test-model",
        key=secret,
        timeout=2.0,
        completion_fn=completion,
    )

    assert result.answered is False
    assert result.reason.startswith("did not answer:")
    assert "[redacted]" in result.reason
    assert secret not in result.reason
    assert secret not in repr(result)


def _choice(model_id, *, free=False, tools=False):
    return ModelChoice(
        id=model_id,
        model=model_id,
        name=model_id,
        provider="test",
        tools=tools,
        free=free,
    )


def test_short_models_follows_nvidia_short_list_order(env):
    choices = (
        _choice("nvidia/nemotron-3.5-lightning-30b-a3b", tools=True),
        _choice("nvidia/nemotron-3.5-super-vl-120b-a12b", tools=True),
        _choice("nvidia/other-model", tools=True),
    )

    assert _short_models("nvidia", choices) == [
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
    ]


def test_short_models_picks_free_tool_models_for_openrouter(env):
    choices = (
        _choice("vendor/paid", tools=True),
        _choice("vendor/no-tools:free", free=True),
        _choice("vendor/embed-model:free", free=True, tools=True),
        _choice("vendor/free-1:free", free=True, tools=True),
        _choice("vendor/free-2:free", free=True, tools=True),
        _choice("vendor/free-3:free", free=True, tools=True),
        _choice("vendor/free-4:free", free=True, tools=True),
        _choice("vendor/free-5:free", free=True, tools=True),
        _choice("vendor/free-6:free", free=True, tools=True),
    )

    assert _short_models("openrouter", choices) == [
        "vendor/free-1:free",
        "vendor/free-2:free",
        "vendor/free-3:free",
        "vendor/free-4:free",
        "vendor/free-5:free",
    ]
