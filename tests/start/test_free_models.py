"""Tests for the free-model first step, with fakes for the network."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from snodo.cli.commands import start_model_access
from snodo.infrastructure.model_discovery import ModelInfo
from snodo.start import free_models, models_step


class Screen:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def print(self, text: str = "") -> None:
        self.lines.append(str(text))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


class Inputs:
    def __init__(self, answers=(), secrets=()) -> None:
        self.answers = list(answers)
        self.secrets = list(secrets)
        self.prompts: list[str] = []
        self.secret_prompts: list[str] = []

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise AssertionError(f"unexpected question: {prompt!r}")
        return self.answers.pop(0)

    def read_secret(self, prompt: str) -> str:
        self.secret_prompts.append(prompt)
        if not self.secrets:
            raise AssertionError(f"unexpected secret question: {prompt!r}")
        return self.secrets.pop(0)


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
    monkeypatch.setattr(models_step, "_supports_tools", lambda model: True)
    monkeypatch.setattr("litellm.supports_function_calling", lambda **kwargs: True)
    return home


def read_config(home):
    return yaml.safe_load((home / "config.yml").read_text(encoding="utf-8"))


def nvidia_info(name, *, context=131072):
    return ModelInfo(
        provider="nvidia",
        id=f"nvidia/{name}",
        full_string=f"nvidia/nvidia/{name}",
        display_name=name,
        context_window=context,
    )


def openrouter_info(model_id, *, context=131072):
    return ModelInfo(
        provider="openrouter",
        id=model_id,
        full_string=f"openrouter/{model_id}",
        display_name=model_id,
        context_window=context,
    )


def install_models(monkeypatch, infos):
    monkeypatch.setattr(
        models_step,
        "discover_models",
        lambda providers, force_refresh=False: list(infos),
    )


def install_completion(monkeypatch, outcome):
    """Make completion answer or raise according to *outcome*.

    *outcome* maps a substring of the model name to an exception to raise, or
    to ``None`` for a successful answer.
    """
    calls: list[str] = []

    def fake_completion(**kwargs):
        model = str(kwargs.get("model", ""))
        calls.append(model)
        for needle, action in outcome.items():
            if needle in model:
                if isinstance(action, BaseException):
                    raise action
                if isinstance(action, type) and issubclass(action, BaseException):
                    raise action("failed")
                return SimpleNamespace(choices=[])
        return SimpleNamespace(choices=[])

    monkeypatch.setattr("litellm.completion", fake_completion)
    return calls


def no_cloud(monkeypatch):
    from snodo.cli.commands import cloud_cmd, config_pull_cmd

    def fail(*args, **kwargs):
        raise AssertionError("must not contact snodo cloud")

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fail)
    monkeypatch.setattr(config_pull_cmd, "fetch_shared_config", fail)
    monkeypatch.setattr(config_pull_cmd, "resolve_cloud_credential", fail)


def test_provider_words_addresses_and_short_list_are_in_one_place():
    assert free_models.NVIDIA_KEY_URL == "https://build.nvidia.com"
    assert free_models.OPENROUTER_KEY_URL == "https://openrouter.ai/keys"
    assert free_models.NVIDIA_LIMITS == (
        "NVIDIA offers these models for testing and evaluation, and may record "
        "what you send. A starter project is a good first choice."
    )
    assert free_models.OPENROUTER_LIMITS == (
        "OpenRouter limits its free models to a number of requests a day, and a "
        "larger task can use that up."
    )
    assert free_models.NVIDIA_SHORT_LIST[0] == "nemotron-3.5-super-vl-120b-a12b"
    assert free_models.NVIDIA_SHORT_LIST[1] == "nemotron-3.5-lightning-30b-a3b"
    assert free_models.PROBE_TIMEOUT_SECONDS == 20.0
    assert (
        free_models.CLOUD_POINTER
        == "Your team has a config in snodo cloud? `snodo cloud login`, then "
        "`snodo config pull`."
    )


def test_nvidia_from_empty_config_to_all_roles_with_enter(env, monkeypatch):
    no_cloud(monkeypatch)
    install_models(monkeypatch, [nvidia_info("nemotron-3.5-super-vl-120b-a12b")])
    calls = install_completion(monkeypatch, {})
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=["nvapi-secret-123456"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    config = read_config(env)
    model = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert config["llm"]["coder"]["model"] == model
    assert config["llm"]["validator"]["model"] == model
    assert config["llm"]["classifier"]["model"] == model
    assert config["llm"]["recon"]["models"] == [model]
    assert config["llm"]["coder"]["max_tool_turns"] == 30
    assert config["providers"]["nvidia"]["api_key"] == "nvapi-secret-123456"
    assert calls and "nemotron-3.5-super-vl" in calls[0]
    assert "https://build.nvidia.com" in screen.text
    assert free_models.NVIDIA_LIMITS in screen.text
    assert "Trying nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b" in screen.text
    assert "answered in" in screen.text
    assert "seconds" in screen.text
    assert "nvapi-secret-123456" not in screen.text
    assert "Coder turn limit set to 30." in screen.text


def test_openrouter_from_empty_config_to_all_roles_with_enter(env, monkeypatch):
    no_cloud(monkeypatch)
    install_models(
        monkeypatch,
        [
            openrouter_info("vendor/paid-model", context=131072),
            openrouter_info("vendor/embed-model:free", context=131072),
            openrouter_info("vendor/free-tools-a:free", context=131072),
        ],
    )
    calls = install_completion(monkeypatch, {})
    screen = Screen()
    inputs = Inputs(answers=["", "2", ""], secrets=["sk-or-secret-123456"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    model = "openrouter/vendor/free-tools-a:free"
    config = read_config(env)
    assert config["llm"]["coder"]["model"] == model
    assert config["llm"]["validator"]["model"] == model
    assert config["llm"]["classifier"]["model"] == model
    assert config["llm"]["recon"]["models"] == [model]
    assert calls and "free-tools-a:free" in calls[0]
    assert "https://openrouter.ai/keys" in screen.text
    assert free_models.OPENROUTER_LIMITS in screen.text
    assert "sk-or-secret-123456" not in screen.text


def test_short_list_first_name_missing_uses_second(env, monkeypatch):
    install_models(monkeypatch, [nvidia_info("nemotron-3.5-lightning-30b-a3b")])
    calls = install_completion(monkeypatch, {})
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=["nvapi-secret"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert len(calls) == 1
    assert "lightning" in calls[0]
    assert "super-vl" not in screen.text.split("Trying")[-1]
    model = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"
    assert read_config(env)["llm"]["coder"]["model"] == model


def test_first_closed_to_account_second_is_proposed(env, monkeypatch):
    install_models(
        monkeypatch,
        [
            nvidia_info("nemotron-3.5-super-vl-120b-a12b"),
            nvidia_info("nemotron-3.5-lightning-30b-a3b"),
        ],
    )
    calls = install_completion(
        monkeypatch,
        {"super-vl": RuntimeError("404 Not found for account")},
    )
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=["nvapi-secret"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert len(calls) == 2
    assert "closed to this account" in screen.text
    assert "nemotron-3.5-lightning-30b-a3b" in screen.text
    model = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"
    assert read_config(env)["llm"]["coder"]["model"] == model


def test_too_slow_model_is_named_and_next_is_proposed(env, monkeypatch):
    install_models(
        monkeypatch,
        [
            nvidia_info("nemotron-3.5-super-vl-120b-a12b"),
            nvidia_info("nemotron-3.5-lightning-30b-a3b"),
        ],
    )
    install_completion(
        monkeypatch,
        {"super-vl": TimeoutError("timed out")},
    )
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=["nvapi-secret"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert "too slow" in screen.text
    assert "20 seconds" in screen.text
    model = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"
    assert read_config(env)["llm"]["coder"]["model"] == model


def test_none_answers_in_time_offers_other_provider_and_another_key(
    env, monkeypatch,
):
    install_models(monkeypatch, [nvidia_info("nemotron-3.5-super-vl-120b-a12b")])
    install_completion(monkeypatch, {"nemotron": TimeoutError("timed out")})
    screen = Screen()
    inputs = Inputs(answers=["3"], secrets=["nvapi-secret", ""])

    outcome = start_model_access.free_models_flow(
        screen,
        ask=inputs.ask,
        read_secret=inputs.read_secret,
        provider="nvidia",
    )

    assert outcome == "back"
    assert "No model answered within 20 seconds." in screen.text
    assert "OpenRouter" in screen.text
    assert "other provider" in screen.text
    assert "another API key" in screen.text


def test_slowest_but_answering_model_is_proposed_when_none_in_time(
    env, monkeypatch,
):
    monkeypatch.setattr(free_models, "PROBE_TIMEOUT_SECONDS", 0.001)
    from snodo.cli.commands import start_model_access as module

    module.PROBE_TIMEOUT_SECONDS = module._DEFAULT_PROBE_TIMEOUT
    install_models(
        monkeypatch,
        [
            nvidia_info("nemotron-3.5-super-vl-120b-a12b"),
            nvidia_info("nemotron-3.5-lightning-30b-a3b"),
        ],
    )

    times = iter([0.0, 25.0, 0.0, 5.0])
    monkeypatch.setattr(
        "snodo.cli.commands.start_model_access.time.perf_counter",
        lambda: next(times),
    )
    install_completion(monkeypatch, {})
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=["nvapi-secret"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert "fastest model that answered" in screen.text
    model = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"
    assert read_config(env)["llm"]["coder"]["model"] == model


def test_provider_list_with_embedding_models_does_not_offer_them(
    env, monkeypatch,
):
    install_models(
        monkeypatch,
        [
            nvidia_info("nemotron-3.5-super-vl-120b-a12b", context=0),
            nvidia_info("nvidia/embed-qa-4", context=0),
            nvidia_info("nvidia/safety-guard", context=8192),
        ],
    )
    install_completion(monkeypatch, {})
    screen = Screen()
    inputs = Inputs(
        answers=["", "", "2", ""],
        secrets=["nvapi-secret"],
    )

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert "embed-qa-4" not in screen.text
    assert "safety-guard" not in screen.text
    assert "left out" in screen.text
    assert "unknown context size or under 32,000 tokens" in screen.text


def test_provider_list_cannot_be_read_nvidia_proposes_first_short_name(
    env, monkeypatch,
):
    install_models(monkeypatch, [])
    calls = install_completion(monkeypatch, {})
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=["nvapi-secret"])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert "The NVIDIA model list could not be read." in screen.text
    model = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert model in screen.text
    assert calls
    assert read_config(env)["llm"]["coder"]["model"] == model


def test_provider_list_cannot_be_read_openrouter_asks_for_a_name(
    env, monkeypatch,
):
    install_models(monkeypatch, [])
    screen = Screen()
    inputs = Inputs(
        answers=["", "2", "openrouter/vendor/typed:free"],
        secrets=["sk-or-secret"],
    )

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert "The OpenRouter model list could not be read." in screen.text
    assert "Model for all roles: " in inputs.prompts
    assert read_config(env)["llm"]["coder"]["model"] == "openrouter/vendor/typed:free"


def test_refused_key_names_no_key_and_offers_another(env, monkeypatch):
    secret = "sk-refused-secret-998877"
    install_models(
        monkeypatch,
        [nvidia_info("nemotron-3.5-super-vl-120b-a12b")],
    )
    install_completion(
        monkeypatch,
        {"nemotron": RuntimeError(f"401 Unauthorized invalid api key {secret}")},
    )
    screen = Screen()
    inputs = Inputs(answers=["3"], secrets=[secret, ""])

    outcome = start_model_access.free_models_flow(
        screen,
        ask=inputs.ask,
        read_secret=inputs.read_secret,
        provider="nvidia",
    )

    assert outcome == "back"
    assert "the key was refused" in screen.text
    assert "The provider refused the key." in screen.text
    assert "another API key" in screen.text
    assert secret not in screen.text
    config = read_config(env)
    assert "model" not in config.get("llm", {}).get("coder", {})


def test_key_is_never_in_any_output_when_saving_fails(env, monkeypatch):
    secret = "nvapi-super-secret-112233"
    install_models(monkeypatch, [nvidia_info("nemotron-3.5-super-vl-120b-a12b")])
    install_completion(monkeypatch, {})
    original = models_step.use_own_key
    calls = {"n": 0}

    def failing(provider, key, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return original(provider, key, **kwargs)
        raise RuntimeError(f"could not save {key}")

    monkeypatch.setattr(models_step, "use_own_key", failing)
    screen = Screen()
    inputs = Inputs(answers=["", "", ""], secrets=[secret])

    start_model_access.handle_model_access(
        screen, ask=inputs.ask, read_secret=inputs.read_secret,
    )

    assert secret not in screen.text
    assert "[redacted]" in screen.text
