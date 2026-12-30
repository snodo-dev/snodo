"""Tests for finding a model that answers with a key that is already stored."""

from __future__ import annotations

import pytest
import yaml

from snodo.start import models_step, stored_key
from snodo.start.memory import config_fingerprint, load_start
from snodo.start.model_probe import ProbeResult
from snodo.start.models_step import ModelChoice
from snodo.start.stored_key import has_stored_key, prepare_models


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


def write_config(home, data):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yml").write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8",
    )


def read_config(home):
    return yaml.safe_load((home / "config.yml").read_text(encoding="utf-8"))


def nvidia_choice(short_name):
    return ModelChoice(
        id=f"nvidia/{short_name}",
        model=f"nvidia/nvidia/{short_name}",
        name=short_name,
        provider="nvidia",
        tools=True,
    )


def openrouter_choice(model_id, *, free=True, tools=True):
    return ModelChoice(
        id=model_id,
        model=f"openrouter/{model_id}",
        name=model_id,
        provider="openrouter",
        tools=tools,
        free=free,
    )


def install_choices(monkeypatch, choices):
    monkeypatch.setattr(
        models_step,
        "configured_model_choices",
        lambda home=None: tuple(choices),
    )


def test_prepare_models_saves_the_first_model_that_answers(env, monkeypatch):
    secret = "nvapi-stored-secret-123456"
    write_config(env, {"providers": {"nvidia": {"api_key": secret}}})
    install_choices(
        monkeypatch,
        [
            nvidia_choice("nemotron-3.5-lightning-30b-a3b"),
            nvidia_choice("nemotron-3.5-super-vl-120b-a12b"),
        ],
    )
    seen_keys = []

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        seen_keys.append(key)
        return ProbeResult(model, True, 0.42, got_answer=True)

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("nvidia", lines.append)

    expected = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert result.ok is True
    assert result.model == expected
    assert result.chosen_model == expected
    assert result.refused_key is False
    assert result.message == f"{expected} answered and was saved for every role."
    assert [attempt.model for attempt in result.attempts] == [expected]
    assert result.attempts[0].reason == ""
    assert len(lines) == 1
    assert expected in lines[0]
    assert "answered in 0.42 seconds" in lines[0]
    assert seen_keys == [secret]

    config = read_config(env)
    assert config["llm"] == {
        "coder": {"model": expected, "max_tool_turns": 30},
        "validator": {"model": expected},
        "classifier": {"model": expected},
        "recon": {"models": [expected]},
    }
    memory = load_start(env)
    assert isinstance(memory.models_checked_at, float)
    assert memory.models_fingerprint == config_fingerprint(env)
    assert secret not in repr(result)
    assert all(secret not in line for line in lines)


def test_first_too_slow_and_second_answers(env, monkeypatch):
    secret = "nvapi-stored-secret-654321"
    write_config(env, {"providers": {"nvidia": {"api_key": secret}}})
    install_choices(
        monkeypatch,
        [
            nvidia_choice("nemotron-3.5-super-vl-120b-a12b"),
            nvidia_choice("nemotron-3.5-lightning-30b-a3b"),
        ],
    )
    slow = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
    fast = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        if model == slow:
            return ProbeResult(
                model,
                False,
                20.0,
                "too slow (no answer within 20 seconds)",
                timed_out=True,
            )
        return ProbeResult(model, True, 1.5, got_answer=True)

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("nvidia", lines.append)

    assert result.ok is True
    assert result.model == fast
    assert [attempt.model for attempt in result.attempts] == [slow, fast]
    assert result.attempts[0].reason == "too slow (no answer within 20 seconds)"
    assert result.attempts[1].reason == ""
    assert len(lines) == 2
    assert slow in lines[0] and "too slow" in lines[0]
    assert fast in lines[1] and "answered" in lines[1]
    assert read_config(env)["llm"]["coder"]["model"] == fast
    assert all(secret not in line for line in lines)


def test_openrouter_tries_free_tool_models_in_list_order(env, monkeypatch):
    secret = "sk-or-stored-secret-123456"
    write_config(env, {"providers": {"openrouter": {"api_key": secret}}})
    install_choices(
        monkeypatch,
        [
            openrouter_choice("vendor/paid", free=False, tools=True),
            openrouter_choice("vendor/no-tools:free", free=True, tools=False),
            openrouter_choice("vendor/free-a:free"),
            openrouter_choice("vendor/free-b:free"),
        ],
    )
    tried = []

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        tried.append(model)
        return ProbeResult(model, True, 0.1, got_answer=True)

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("openrouter", lines.append)

    assert result.ok is True
    assert tried == ["openrouter/vendor/free-a:free"]
    assert result.model == "openrouter/vendor/free-a:free"
    assert read_config(env)["llm"]["coder"]["model"] == "openrouter/vendor/free-a:free"
    assert len(lines) == 1


def test_refused_key_stops_at_once_and_changes_nothing(env, monkeypatch):
    secret = "sk-refused-stored-secret-998877"
    write_config(env, {"providers": {"openrouter": {"api_key": secret}}})
    before = (env / "config.yml").read_bytes()
    install_choices(
        monkeypatch,
        [
            openrouter_choice("vendor/free-a:free"),
            openrouter_choice("vendor/free-b:free"),
        ],
    )
    tried = []

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        tried.append(model)
        return ProbeResult(
            model, False, 0.2, "the key was refused", refused_key=True,
        )

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("openrouter", lines.append)

    assert result.ok is False
    assert result.model is None
    assert result.refused_key is True
    assert "refused the key" in result.message
    assert tried == ["openrouter/vendor/free-a:free"]
    assert len(result.attempts) == 1
    assert result.attempts[0].reason == "the key was refused"
    assert len(lines) == 1
    assert (env / "config.yml").read_bytes() == before
    assert load_start(env).models_checked_at is None
    assert secret not in repr(result)
    assert secret not in lines[0]


def test_no_model_answers_leaves_config_byte_for_byte(env, monkeypatch):
    secret = "sk-no-answer-secret-112233"
    write_config(env, {"providers": {"openrouter": {"api_key": secret}}})
    before = (env / "config.yml").read_bytes()
    install_choices(
        monkeypatch,
        [
            openrouter_choice("vendor/free-a:free"),
            openrouter_choice("vendor/free-b:free"),
        ],
    )

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        if model.endswith("free-a:free"):
            return ProbeResult(
                model, False, 20.0, "too slow", timed_out=True,
            )
        return ProbeResult(model, False, 0.1, "closed to this account")

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("openrouter", lines.append)

    assert result.ok is False
    assert result.model is None
    assert result.refused_key is False
    assert "No model answered" in result.message
    assert [attempt.reason for attempt in result.attempts] == [
        "too slow",
        "closed to this account",
    ]
    assert len(lines) == 2
    assert (env / "config.yml").read_bytes() == before
    assert load_start(env).models_checked_at is None


def test_another_provider_tries_tools_models_at_most_five(env, monkeypatch):
    secret = "custom-secret-key-556677"
    write_config(env, {"providers": {"mycorp": {"api_key": secret}}})
    choices = [
        ModelChoice(
            id="other/model",
            model="other/model",
            name="other/model",
            provider="other",
            tools=True,
        ),
        ModelChoice(
            id="mycorp/embed-model",
            model="mycorp/embed-model",
            name="mycorp/embed-model",
            provider="mycorp",
            tools=True,
        ),
        ModelChoice(
            id="mycorp/no-tools",
            model="mycorp/no-tools",
            name="mycorp/no-tools",
            provider="mycorp",
            tools=False,
        ),
    ]
    for number in range(1, 8):
        choices.append(
            ModelChoice(
                id=f"mycorp/model-{number}",
                model=f"mycorp/model-{number}",
                name=f"model-{number}",
                provider="mycorp",
                tools=True,
            )
        )
    install_choices(monkeypatch, choices)
    tried = []

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        tried.append(model)
        return ProbeResult(model, False, 0.1, "closed to this account")

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("mycorp", lines.append)

    assert result.ok is False
    assert tried == [f"mycorp/model-{number}" for number in range(1, 6)]
    assert [attempt.model for attempt in result.attempts] == tried
    assert len(lines) == 5
    assert "mycorp/embed-model" not in tried
    assert "mycorp/no-tools" not in tried
    assert "other/model" not in tried


def test_another_provider_saves_the_first_tools_model_that_answers(
    env, monkeypatch,
):
    secret = "custom-secret-key-778899"
    write_config(env, {"providers": {"mycorp": {"api_key": secret}}})
    install_choices(
        monkeypatch,
        [
            ModelChoice(
                id="mycorp/first",
                model="mycorp/first",
                name="first",
                provider="mycorp",
                tools=True,
            ),
            ModelChoice(
                id="mycorp/second",
                model="mycorp/second",
                name="second",
                provider="mycorp",
                tools=True,
            ),
        ],
    )

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        return ProbeResult(model, True, 0.3, got_answer=True)

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("mycorp", lines.append)

    assert result.ok is True
    assert result.model == "mycorp/first"
    assert read_config(env)["llm"]["coder"]["model"] == "mycorp/first"
    assert read_config(env)["llm"]["coder"]["max_tool_turns"] == 30
    assert len(lines) == 1


def test_no_key_stored_makes_no_call_and_changes_nothing(env, monkeypatch):
    write_config(env, {"providers": {"openai": {}}})
    before = (env / "config.yml").read_bytes()

    def fail_probe(*args, **kwargs):
        raise AssertionError("a model must not be tried without a stored key")

    monkeypatch.setattr(stored_key, "probe_model", fail_probe)
    lines = []

    result = prepare_models("openai", lines.append)

    assert result.ok is False
    assert result.model is None
    assert result.refused_key is False
    assert result.attempts == ()
    assert "No key is stored" in result.message
    assert lines == []
    assert (env / "config.yml").read_bytes() == before
    assert has_stored_key("openai") is False


def test_has_stored_key_reads_config_and_environment_without_a_call(
    env, monkeypatch,
):
    def fail_probe(*args, **kwargs):
        raise AssertionError("has_stored_key must make no call")

    monkeypatch.setattr(stored_key, "probe_model", fail_probe)
    assert has_stored_key("openai") is False
    write_config(env, {"providers": {"openai": {"api_key": "sk-there-12345678"}}})
    assert has_stored_key("openai") is True
    assert has_stored_key("anthropic") is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env-key-12345678")
    assert has_stored_key("anthropic") is True


def test_a_planted_key_never_appears_in_a_result_or_a_line(env, monkeypatch):
    secret = "planted-opaque-value-9f8e7d"
    write_config(env, {"providers": {"openai": {"api_key": secret}}})
    install_choices(
        monkeypatch,
        [
            ModelChoice(
                id="openai/model-a",
                model="openai/model-a",
                name="model-a",
                provider="openai",
                tools=True,
            ),
        ],
    )
    seen_keys = []

    def fake_probe(model, *, key="", timeout=None, completion_fn=None):
        seen_keys.append(key)
        return ProbeResult(
            model, False, 0.1, f"provider said no and repeated {secret}",
        )

    monkeypatch.setattr(stored_key, "probe_model", fake_probe)
    lines = []

    result = prepare_models("openai", lines.append)

    assert seen_keys == [secret]
    assert result.ok is False
    assert secret not in repr(result)
    assert secret not in result.message
    assert all(secret not in attempt.reason for attempt in result.attempts)
    assert all("[redacted]" in attempt.reason for attempt in result.attempts)
    assert len(lines) == 1
    assert secret not in lines[0]
    assert "[redacted]" in lines[0]


def test_invalid_config_is_left_as_it_is_and_the_sentence_says_so(
    env, monkeypatch,
):
    secret = "nvapi-invalid-config-secret-1234"
    write_config(
        env,
        {
            "unexpected": True,
            "providers": {"nvidia": {"api_key": secret}},
        },
    )
    before = (env / "config.yml").read_bytes()

    def fail_probe(*args, **kwargs):
        raise AssertionError("no model is tried with an invalid config")

    monkeypatch.setattr(stored_key, "probe_model", fail_probe)
    lines = []

    result = prepare_models("nvidia", lines.append)

    assert result.ok is False
    assert result.model is None
    assert result.attempts == ()
    assert "not valid" in result.message
    assert "unexpected" in result.message
    assert lines == []
    assert (env / "config.yml").read_bytes() == before
    assert secret not in repr(result)
