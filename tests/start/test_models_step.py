"""Tests for the getting-started Models step glue."""

from __future__ import annotations

import sys
import time
from types import SimpleNamespace

import pytest
import yaml

from snodo.config import ConfigManager
from snodo.infrastructure.model_discovery import ModelInfo
from snodo.start import models_step
from snodo.start.memory import config_fingerprint, load_start
from snodo.start.models_step import (
    OFFERED_PROVIDERS,
    check_models,
    provider_choices,
    sign_in,
    use_own_key,
)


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
        "GEMINI_API_KEY",
        "CLOUDFLARE_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected question"))
    return home


def write_config(home, data):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yml").write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8",
    )


def read_config(home):
    return yaml.safe_load((home / "config.yml").read_text(encoding="utf-8"))


def test_sign_in_works_and_prints_nothing(env, monkeypatch, capsys):
    from snodo.cli.commands import cloud_cmd

    def fake_login(*, no_browser=False):
        print("✓ Signed in to snodo cloud as Private Person")
        return 0

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fake_login)

    result = sign_in()

    assert result.ok is True
    assert result.signed_in is True
    assert result.cancelled is False
    assert "signed in" in result.message.lower()
    assert "Private Person" not in repr(result)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_sign_in_cancelled(env, monkeypatch, capsys):
    from snodo.cli.commands import cloud_cmd

    def fake_login(*, no_browser=False):
        print("Cloud sign-in was denied. Run `snodo cloud login` to try again.", file=sys.stderr)
        return 1

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fake_login)

    result = sign_in()

    assert result.ok is False
    assert result.signed_in is False
    assert result.cancelled is True
    assert "cancelled" in result.message.lower()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_sign_in_keyboard_interrupt_is_cancelled(env, monkeypatch):
    from snodo.cli.commands import cloud_cmd

    def fake_login(*, no_browser=False):
        raise KeyboardInterrupt

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fake_login)

    result = sign_in()

    assert result.ok is False
    assert result.cancelled is True
    assert "cancelled" in result.message.lower()


def test_sign_in_streams_lines_while_it_waits_and_never_streams_a_token(
    env, monkeypatch, capsys,
):
    from snodo.cli.commands import cloud_cmd

    seen = []

    def fake_login(*, no_browser=False):
        print("Open https://sign-in.example.test/start")
        assert seen == ["Open https://sign-in.example.test/start"]
        print("Compare code ABCD-EFGH")
        assert seen[-1] == "Compare code ABCD-EFGH"
        print("token=super-secret-token-value")
        return 0

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fake_login)

    result = sign_in(seen.append)

    assert result.ok is True
    assert "Open https://sign-in.example.test/start" in seen
    assert "Compare code ABCD-EFGH" in seen
    assert all("super-secret-token-value" not in line for line in seen)
    assert "super-secret-token-value" not in repr(result)
    assert capsys.readouterr() == ("", "")


def test_offered_providers_are_alphabetical_including_configured(env):
    assert OFFERED_PROVIDERS == ("anthropic", "deepseek", "google", "openai", "openrouter")
    write_config(
        env,
        {"providers": {"zeta": {"base_url": "https://zeta.invalid"}, "custom": {}}},
    )

    choices = provider_choices()

    assert choices == (
        "anthropic", "custom", "deepseek", "google", "openai", "openrouter", "zeta",
    )
    assert list(choices) == sorted(choices)


def test_own_key_stores_key_and_chosen_models_with_models_returned(env, monkeypatch, capsys):
    secret = "sk-or-secret-key-1234567890"
    infos = [
        ModelInfo(
            provider="openrouter",
            id="vendor/z-no-tools:free",
            full_string="openrouter/vendor/z-no-tools:free",
            display_name="No tools",
        ),
        ModelInfo(
            provider="openrouter",
            id="vendor/b-paid",
            full_string="openrouter/vendor/b-paid",
            display_name="Paid tools",
        ),
        ModelInfo(
            provider="openrouter",
            id="vendor/a-free:free",
            full_string="openrouter/vendor/a-free:free",
            display_name="Free tools",
        ),
    ]
    monkeypatch.setattr(
        models_step, "discover_models",
        lambda providers, force_refresh=False: infos,
    )
    monkeypatch.setattr(
        models_step,
        "_supports_tools",
        lambda model: "no-tools" not in model,
    )

    result = use_own_key(
        "openrouter",
        secret,
        coder_model="openrouter/vendor/b-paid",
        validator_model="openrouter/vendor/a-free:free",
        classifier_model="openrouter/vendor/a-free:free",
    )

    assert result.ok is True
    assert result.key_stored is True
    assert result.provider == "openrouter"
    assert result.coder_model == "openrouter/vendor/b-paid"
    assert result.validator_model == "openrouter/vendor/a-free:free"
    assert result.classifier_model == "openrouter/vendor/a-free:free"
    assert [choice.model for choice in result.models] == [
        "openrouter/vendor/a-free:free",
        "openrouter/vendor/b-paid",
        "openrouter/vendor/z-no-tools:free",
    ]
    assert [choice.tools for choice in result.models] == [True, True, False]
    assert [choice.free for choice in result.models] == [True, False, True]
    assert result.max_tool_turns_set is True
    assert "30" in result.message

    config = read_config(env)
    assert config["providers"]["openrouter"]["api_key"] == secret
    assert config["llm"] == {
        "coder": {
            "model": "openrouter/vendor/b-paid",
            "max_tool_turns": 30,
        },
        "validator": {"model": "openrouter/vendor/a-free:free"},
        "classifier": {"model": "openrouter/vendor/a-free:free"},
        "recon": {"models": ["openrouter/vendor/a-free:free"]},
    }
    assert secret not in repr(result)
    assert capsys.readouterr() == ("", "")


def test_own_key_fills_classifier_and_recon_from_validator(env, monkeypatch):
    secret = "sk-nvidia-secret-1234567890"
    monkeypatch.setattr(
        models_step, "discover_models",
        lambda providers, force_refresh=False: [],
    )

    result = use_own_key(
        "nvidia",
        secret,
        coder_model="nvidia/model-a",
        validator_model="nvidia/model-b",
    )

    assert result.ok is True
    assert result.classifier_model == "nvidia/model-b"
    assert result.recon_model == "nvidia/model-b"
    config = read_config(env)
    assert config["llm"]["coder"]["model"] == "nvidia/model-a"
    assert config["llm"]["validator"]["model"] == "nvidia/model-b"
    assert config["llm"]["classifier"]["model"] == "nvidia/model-b"
    assert config["llm"]["recon"]["models"] == ["nvidia/model-b"]
    assert all(
        model.startswith("nvidia/")
        for model in (
            config["llm"]["coder"]["model"],
            config["llm"]["validator"]["model"],
            config["llm"]["classifier"]["model"],
            *config["llm"]["recon"]["models"],
        )
    )
    assert secret not in repr(result)


def test_own_key_keeps_existing_classifier_and_recon(env, monkeypatch):
    secret = "sk-existing-secret-1234567890"
    monkeypatch.setattr(
        models_step, "discover_models",
        lambda providers, force_refresh=False: [],
    )
    write_config(
        env,
        {
            "providers": {"openai": {}},
            "llm": {
                "classifier": {"model": "openai/old-classifier"},
                "recon": {"models": ["openai/old-recon"]},
            },
        },
    )

    result = use_own_key(
        "openai",
        secret,
        coder_model="openai/model-a",
        validator_model="openai/model-b",
    )

    assert result.ok is True
    assert result.classifier_model is None
    assert result.recon_model is None
    config = read_config(env)
    assert config["llm"]["coder"]["model"] == "openai/model-a"
    assert config["llm"]["validator"]["model"] == "openai/model-b"
    assert config["llm"]["classifier"]["model"] == "openai/old-classifier"
    assert config["llm"]["recon"]["models"] == ["openai/old-recon"]
    assert secret not in repr(result)


def test_check_models_after_own_key_never_asks_the_default_model(
    env, monkeypatch, tmp_path, capsys,
):
    _isolate_check(monkeypatch, tmp_path)
    monkeypatch.setattr(
        models_step, "discover_models",
        lambda providers, force_refresh=False: [],
    )
    result = use_own_key(
        "openai",
        "sk-check-secret-1234567890",
        coder_model="openai/model-a",
        validator_model="openai/model-a",
    )
    assert result.ok is True
    from snodo.cli.commands.models_cmd import _configured_models
    from snodo.config import DEFAULT_MODEL

    roles = _configured_models()
    assert {role for role, _model in roles} == {
        "coder", "validator", "classifier", "recon",
    }
    assert all(model == "openai/model-a" for _role, model in roles)

    asked = []

    def canary(model, role="validator", completion_fn=None):
        asked.append(model)
        return None

    checked = check_models(canary_call=canary)

    assert checked.ok is True
    assert asked
    assert all(model != DEFAULT_MODEL for model in asked)
    assert all(model == "openai/model-a" for model in asked)
    assert capsys.readouterr() == ("", "")


def test_own_key_accepts_other_configured_provider(env, monkeypatch):
    secret = "custom-secret-key-987654321"
    monkeypatch.setattr(
        models_step, "discover_models",
        lambda providers, force_refresh=False: [],
    )
    write_config(
        env,
        {"providers": {"mycorp": {"models_endpoint": "https://models.mycorp.invalid"}}},
    )

    result = use_own_key("mycorp", secret, coder_model="mycorp/model-a")

    assert result.ok is True
    assert result.key_stored is True
    assert read_config(env)["providers"]["mycorp"]["api_key"] == secret
    assert read_config(env)["llm"]["coder"]["model"] == "mycorp/model-a"
    assert secret not in repr(result)


def test_own_key_way_never_calls_snodo_cloud(env, monkeypatch):
    from snodo.cli.commands import cloud_cmd, config_pull_cmd

    def fail_cloud(*args, **kwargs):
        raise AssertionError("the own-key way must not contact snodo cloud")

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fail_cloud)
    monkeypatch.setattr(config_pull_cmd, "fetch_shared_config", fail_cloud)
    monkeypatch.setattr(config_pull_cmd, "resolve_cloud_credential", fail_cloud)
    monkeypatch.setattr(
        models_step,
        "discover_models",
        lambda providers, force_refresh=False: [
            SimpleNamespace(
                id="gpt-4o",
                full_string="openai/gpt-4o",
                display_name="GPT-4o",
                context_window=128000,
            )
        ],
    )
    monkeypatch.setattr(models_step, "_supports_tools", lambda model: True)

    result = use_own_key(
        "openai",
        "sk-openai-secret-12345678",
        coder_model="openai/gpt-4o",
        validator_model="openai/gpt-4o",
        classifier_model="openai/gpt-4o",
    )

    assert result.ok is True
    assert result.models[0].model == "openai/gpt-4o"
    assert not (env / "cloud_oauth.json").exists()


def test_own_key_keeps_an_existing_turn_limit(env, monkeypatch):
    secret = "sk-keep-secret-1234567890"
    monkeypatch.setattr(
        models_step, "discover_models",
        lambda providers, force_refresh=False: [],
    )
    write_config(
        env,
        {
            "providers": {"openai": {}},
            "llm": {"coder": {"max_tool_turns": 12}},
        },
    )

    result = use_own_key("openai", secret, coder_model="openai/model-a")

    assert result.ok is True
    assert result.max_tool_turns_set is False
    assert "30" not in result.message
    assert read_config(env)["llm"]["coder"]["max_tool_turns"] == 12
    assert secret not in repr(result)


def test_own_key_error_and_results_never_contain_key(env, monkeypatch):
    secret = "sk-super-secret-key-5566778899"

    def failing_add_key(self, provider, key):
        raise RuntimeError(f"could not store key {key}")

    monkeypatch.setattr(ConfigManager, "add_key", failing_add_key)

    result = use_own_key("openai", secret)

    assert result.ok is False
    assert result.key_stored is False
    assert secret not in repr(result)
    assert "[redacted]" in result.message


def _isolate_check(monkeypatch, tmp_path):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: str(tmp_path))
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda root: (None, None),
    )
    monkeypatch.setattr(
        ConfigManager,
        "_provider_for_model",
        staticmethod(lambda model: model.split("/", 1)[0]),
    )
    monkeypatch.setattr(ConfigManager, "provider_uses_oauth", lambda self, provider: False)
    monkeypatch.setattr(
        ConfigManager,
        "resolve_litellm_model",
        staticmethod(lambda model: model),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)


def test_check_models_reports_one_line_per_role_and_one_failure(env, monkeypatch, tmp_path, capsys):
    secret = "sk-abcdefgh12345678"
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": secret}},
        },
    )

    def canary(model, role="validator", completion_fn=None):
        if model == "anthropic/bad":
            raise RuntimeError(f"provider rejected request for {secret}")
        return None

    result = check_models(
        configured_models=lambda: [
            ("coder", "openai/good"),
            ("validator", "anthropic/bad"),
            ("classifier", "openai/good"),
        ],
        canary_call=canary,
    )

    assert result.ok is False
    assert result.remembered is False
    assert len(result.roles) == 3
    assert [item.role for item in result.roles] == ["coder", "validator", "classifier"]
    assert [item.answered for item in result.roles] == [True, False, True]
    assert "answered" in result.roles[0].sentence
    assert "openai/good" in result.roles[0].sentence
    assert "did not answer" in result.roles[1].sentence
    assert "anthropic/bad" in result.roles[1].sentence
    assert len(result.lines) == 3
    assert secret not in repr(result)
    assert load_start().models_checked_at is None
    assert capsys.readouterr() == ("", "")


def test_check_models_remembers_a_good_result(env, monkeypatch, tmp_path):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
        },
    )

    def canary(model, role="validator", completion_fn=None):
        return None

    result = check_models(
        configured_models=lambda: [
            ("coder", "openai/good"),
            ("validator", "openai/good"),
            ("classifier", "openai/good"),
        ],
        canary_call=canary,
    )

    assert result.ok is True
    assert result.remembered is True
    assert all(item.answered is True for item in result.roles)
    memory = load_start()
    assert isinstance(memory.models_checked_at, float)
    assert memory.models_checked_at <= time.time()
    assert memory.models_fingerprint == config_fingerprint()


def test_check_models_used_up_free_allowance_includes_renewal_time(
    env, monkeypatch, tmp_path, capsys,
):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openrouter/free",
            "providers": {"openrouter": {"api_key": "sk-or-test-1234567890"}},
        },
    )

    def canary(model, role="validator", completion_fn=None):
        raise RuntimeError(
            "429 Rate limit exceeded: free-models-per-day; "
            "resets at 2026-12-30T00:00:00Z. Add 10 credits for more."
        )

    result = check_models(
        configured_models=lambda: [("coder", "openrouter/free")],
        canary_call=canary,
    )

    assert result.ok is False
    assert result.remembered is False
    role = result.roles[0]
    assert role.answered is False
    assert role.allowance_used is True
    assert role.renews_at == "at 2026-12-30T00:00:00Z"
    sentence = role.sentence.lower()
    assert "free allowance" in sentence
    assert "used up" in sentence
    assert "2026-12-30t00:00:00z" in sentence
    assert "renews" in sentence
    assert capsys.readouterr() == ("", "")


def test_check_models_free_allowance_without_renewal_time(env, monkeypatch, tmp_path):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openrouter/free",
            "providers": {"openrouter": {"api_key": "sk-or-test-1234567890"}},
        },
    )

    def canary(model, role="validator", completion_fn=None):
        raise RuntimeError("Rate limit exceeded: free-models-per-day")

    result = check_models(
        configured_models=lambda: [("validator", "openrouter/free")],
        canary_call=canary,
    )

    role = result.roles[0]
    assert role.allowance_used is True
    assert role.renews_at is None
    assert "free allowance is used up" in role.sentence.lower()
    assert "renews" not in role.sentence.lower()


def test_no_key_in_pull_or_check_results(env, monkeypatch, tmp_path):
    secret = "sk-old-literal-secret-99887766"
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "local",
            "providers": {"openai": {"api_key": secret}},
        },
    )

    def canary(model, role="validator", completion_fn=None):
        raise RuntimeError(f"failed with {secret}")

    checked = check_models(
        configured_models=lambda: [("coder", "openai/bad")],
        canary_call=canary,
    )

    text = repr(checked)
    assert secret not in text
    assert "[redacted]" in checked.roles[0].reason


def test_check_models_outside_a_project_prints_no_missing_protocol_error(
    env, monkeypatch, tmp_path, capsys,
):
    monkeypatch.chdir(tmp_path)
    secret = "sk-outside-secret-12345678"
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": secret}},
        },
    )
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: None)
    monkeypatch.setattr(
        ConfigManager,
        "_provider_for_model",
        staticmethod(lambda model: model.split("/", 1)[0]),
    )
    monkeypatch.setattr(ConfigManager, "provider_uses_oauth", lambda self, provider: False)
    monkeypatch.setattr(
        ConfigManager,
        "resolve_litellm_model",
        staticmethod(lambda model: model),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)

    result = check_models(
        configured_models=lambda: [("coder", "openai/good")],
        canary_call=lambda model, role="validator", completion_fn=None: None,
    )

    assert result.ok is True
    captured = capsys.readouterr()
    assert "Error" not in captured.out
    assert "Error" not in captured.err
    assert "Protocol file not found" not in captured.err
    assert "snodo init" not in captured.err
    assert secret not in repr(result)


def test_check_models_still_shows_a_real_failure_outside_a_project(
    env, monkeypatch, tmp_path, capsys,
):
    monkeypatch.chdir(tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-failing-secret-12345678"}},
        },
    )
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: None)
    monkeypatch.setattr(
        ConfigManager,
        "_provider_for_model",
        staticmethod(lambda model: model.split("/", 1)[0]),
    )
    monkeypatch.setattr(ConfigManager, "provider_uses_oauth", lambda self, provider: False)
    monkeypatch.setattr(
        ConfigManager,
        "resolve_litellm_model",
        staticmethod(lambda model: model),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)

    def canary(model, role="validator", completion_fn=None):
        raise RuntimeError("provider said no")

    result = check_models(
        configured_models=lambda: [("coder", "openai/bad")],
        canary_call=canary,
    )

    assert result.ok is False
    assert result.roles[0].answered is False
    assert "did not answer" in result.roles[0].sentence
    assert "provider said no" in result.roles[0].sentence
    captured = capsys.readouterr()
    assert "Error" not in captured.err
    assert "Protocol file not found" not in captured.err


def test_check_models_shows_recon_in_plain_words(env, monkeypatch, tmp_path):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-recon-secret-12345678"}},
        },
    )

    result = check_models(
        configured_models=lambda: [("recon", "openai/good")],
        canary_call=lambda model, role="validator", completion_fn=None: None,
    )

    assert result.ok is True
    assert result.roles[0].sentence.startswith("looks around the code (")
    assert "recon" not in result.roles[0].sentence


def test_check_models_dead_recon_model_does_not_hold_up_the_step(
    env, monkeypatch, tmp_path,
):
    from snodo.start.steps import read_steps

    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/good"},
                "validator": {"model": "openai/good"},
            },
        },
    )

    def canary(model, role="validator", completion_fn=None):
        if role == "recon":
            raise RuntimeError(
                "turn 1 failed: litellm.PermissionDeniedError: OpenAIException - "
                "The subscription for this API key's workspace has ended."
            )
        return None

    result = check_models(
        configured_models=lambda: [
            ("coder", "openai/good"),
            ("validator", "openai/good"),
            ("classifier", "openai/good"),
            ("recon", "openai/bad"),
        ],
        canary_call=canary,
    )

    assert result.ok is True
    assert result.remembered is True
    recon = next(item for item in result.roles if item.role == "recon")
    assert recon.answered is False
    assert recon.needed is False
    assert recon.sentence.startswith("The subscription for this key has ended.")
    assert recon.command == "snodo config set llm.recon.models <model>"
    models = next(item for item in read_steps() if item.id == "models")
    assert models.done is True


@pytest.mark.parametrize(
    ("dead_role", "setting"),
    [
        ("coder", "llm.coder.model"),
        ("validator", "llm.validator.model"),
        ("classifier", "llm.classifier.model"),
    ],
)
def test_check_models_dead_needed_role_holds_up_the_step(
    env, monkeypatch, tmp_path, dead_role, setting,
):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/good"},
                "validator": {"model": "openai/good"},
            },
        },
    )

    def canary(model, role="validator", completion_fn=None):
        if role == dead_role:
            raise RuntimeError("turn 1 failed: litellm.AuthenticationError: "
                               "Incorrect API key provided")
        return None

    result = check_models(
        configured_models=lambda: [
            ("coder", "openai/good"),
            ("validator", "openai/good"),
            ("classifier", "openai/good"),
        ],
        canary_call=canary,
    )

    assert result.ok is False
    assert result.remembered is False
    dead = next(item for item in result.roles if item.role == dead_role)
    assert dead.answered is False
    assert dead.needed is True
    assert dead.command == f"snodo config set {setting} <model>"
    assert dead.sentence.startswith("The key was refused.")
    assert load_start().models_checked_at is None


def test_check_models_role_with_two_models_needs_one_answer(
    env, monkeypatch, tmp_path,
):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
            "llm": {
                "coder": {"model": "openai/good"},
                "validator": {"model": "openai/bad"},
                "classifier": {"model": "openai/good"},
            },
        },
    )

    def canary(model, role="validator", completion_fn=None):
        if model == "openai/bad":
            raise RuntimeError(
                "turn 1 failed: litellm.APIConnectionError: OpenAIException - "
                "Connection error."
            )
        return None

    result = check_models(
        configured_models=lambda: [
            ("coder", "openai/good"),
            ("validator", "openai/bad"),
            ("validator", "openai/good"),
            ("classifier", "openai/good"),
        ],
        canary_call=canary,
    )

    assert result.ok is True
    assert result.remembered is True
    validator_roles = [item for item in result.roles if item.role == "validator"]
    assert [item.answered for item in validator_roles] == [False, True]
    assert validator_roles[0].needed is True
    assert validator_roles[0].sentence.startswith("The server could not be reached.")
    assert validator_roles[0].command == "snodo config set llm.validator.model <model>"
    assert validator_roles[1].command == ""


@pytest.mark.parametrize(
    ("raw_reason", "expected_start"),
    [
        (
            "turn 1 failed: litellm.PermissionDeniedError: OpenAIException - "
            "The OpenCode Go subscription for this API key's workspace has ended. "
            "An account https://platform.openai.com/account/billing",
            "The subscription for this key has ended.",
        ),
        (
            "turn 1 failed: litellm.APIConnectionError: OpenAIException - "
            "Connection error.",
            "The server could not be reached.",
        ),
        (
            "turn 1 failed: litellm.AuthenticationError: OpenAIException - "
            "Incorrect API key provided: sk-secret-key-1234567890",
            "The key was refused.",
        ),
        (
            "turn 1 failed: litellm.BadRequestError: OpenAIException - "
            "provider said no about this request",
            "provider said no",
        ),
    ],
)
def test_check_models_failure_sentences_are_plain_and_safe(
    env, monkeypatch, tmp_path, raw_reason, expected_start,
):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-secret-key-1234567890"}},
        },
    )

    def canary(model, role="validator", completion_fn=None):
        raise RuntimeError(raw_reason)

    result = check_models(
        configured_models=lambda: [("coder", "openai/bad")],
        canary_call=canary,
    )

    sentence = result.roles[0].sentence
    assert sentence.startswith(expected_start)
    assert "litellm" not in sentence
    assert "Exception" not in sentence
    assert "sk-secret-key-1234567890" not in sentence
    assert "platform.openai.com" not in sentence
    assert "litellm" not in result.roles[0].reason
    assert "Exception" not in result.roles[0].reason


def test_model_result_types_have_no_second_names():
    from snodo.start.models_step import CheckResult, RoleCheck

    choice = models_step.ModelChoice(
        id="m", model="p/m", name="M", provider="p", tools=True,
    )
    assert not hasattr(choice, "is_free")
    assert not hasattr(choice, "supports_tools")
    role = RoleCheck("coder", "p/m", True, "coder answered.")
    assert not hasattr(role, "line")
    result = CheckResult(True, True, (role,))
    assert result.lines == ("coder answered.",)
    assert not hasattr(result, "sentences")



def _install_fake_oauth(monkeypatch, *, pasted):
    from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient
    from snodo.infrastructure.cloud_oauth_store import load_oauth_state

    for name in (
        "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY",
        "DISPLAY", "WAYLAND_DISPLAY",
    ):
        monkeypatch.delenv(name, raising=False)
    origin = "https://mcp-auth.snodo.dev"
    state = "state-value"
    access_token = "access-secret-token"
    refresh_token = "refresh-secret-token"
    verifier = "verifier-secret"
    manager = SimpleNamespace(
        values=[],
        load=lambda: {"cloud": {"oauth_metadata_url": f"{origin}/metadata"}},
        set_value=lambda path, value: manager.values.append((path, value)),
    )
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: manager)
    metadata = {
        "issuer": origin,
        "authorization_endpoint": f"{origin}/oauth/authorize",
        "token_endpoint": f"{origin}/oauth/token",
        "registration_endpoint": f"{origin}/oauth/register",
        "jwks_uri": f"{origin}/jwks",
    }
    monkeypatch.setattr(
        CloudOAuthClient, "_json_request", lambda self, *args, **kwargs: metadata,
    )
    monkeypatch.setattr(CloudOAuthClient, "register_client", lambda self: "client-id")
    exchanges = []

    def exchange(self, client_id, code, redirect_uri, chosen_verifier):
        exchanges.append((client_id, code, redirect_uri, chosen_verifier))
        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_in": 3600,
        }

    monkeypatch.setattr(CloudOAuthClient, "exchange_code", exchange)
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_client.oauth_state", lambda: state,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_client.pkce_verifier", lambda: verifier,
    )
    prompts = []

    def fake_input(prompt):
        prompts.append(prompt)
        if isinstance(pasted, BaseException):
            raise pasted
        return pasted

    monkeypatch.setattr("builtins.input", fake_input)
    return SimpleNamespace(
        exchanges=exchanges,
        prompts=prompts,
        access_token=access_token,
        refresh_token=refresh_token,
        verifier=verifier,
        state=state,
        origin=origin,
        manager=manager,
        load_oauth_state=load_oauth_state,
    )


def test_sign_in_in_ssh_uses_pasted_code_and_shows_link_and_question(
    env, monkeypatch, capsys,
):
    oauth = _install_fake_oauth(
        monkeypatch, pasted="auth-code#state-value",
    )
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    seen = []

    result = sign_in(seen.append)

    assert result.ok is True
    assert result.signed_in is True
    assert result.cancelled is False
    assert any(
        line.startswith(f"{oauth.origin}/oauth/authorize?") for line in seen
    )
    assert any("Paste the code shown in your browser" in line for line in seen)
    assert any("No browser" in line for line in seen)
    assert oauth.prompts == ["Paste the code shown in your browser: "]
    assert oauth.exchanges[0][1] == "auth-code"
    assert oauth.exchanges[0][2] == f"{oauth.origin}/cli/code"
    assert oauth.exchanges[0][3] == oauth.verifier
    assert oauth.load_oauth_state().access_token == oauth.access_token
    for text in (*seen, repr(result), result.message):
        assert "auth-code" not in text
        assert oauth.access_token not in text
        assert oauth.refresh_token not in text
        assert oauth.verifier not in text
    assert capsys.readouterr() == ("", "")


def test_sign_in_linux_without_display_uses_pasted_code(env, monkeypatch, capsys):
    oauth = _install_fake_oauth(
        monkeypatch, pasted="auth-code#state-value",
    )
    monkeypatch.setattr(sys, "platform", "linux")
    seen = []

    result = sign_in(seen.append)

    assert result.ok is True
    assert any("No browser" in line for line in seen)
    assert any("Paste the code shown in your browser" in line for line in seen)
    assert oauth.exchanges[0][1] == "auth-code"
    assert capsys.readouterr() == ("", "")


def test_sign_in_with_browser_stays_unchanged(env, monkeypatch, capsys):
    from snodo.cli.commands import cloud_cmd

    calls = []

    def fake_login(*, no_browser=False):
        calls.append(no_browser)
        print("Open https://sign-in.example.test/start")
        return 0

    monkeypatch.setattr(cloud_cmd, "cloud_login_command", fake_login)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_CLIENT", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(sys, "platform", "darwin")
    seen = []

    result = sign_in(seen.append)

    assert result.ok is True
    assert calls == [False]
    assert "No browser" not in "\n".join(seen)
    assert "Open https://sign-in.example.test/start" in seen
    assert capsys.readouterr() == ("", "")


def test_sign_in_wrong_pasted_state_hides_code_and_stores_nothing(
    env, monkeypatch, capsys,
):
    oauth = _install_fake_oauth(
        monkeypatch, pasted="auth-code#wrong-state",
    )
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    seen = []

    result = sign_in(seen.append)

    assert result.ok is False
    assert result.signed_in is False
    assert any("state did not match" in line.lower() for line in seen)
    assert oauth.exchanges == []
    assert oauth.load_oauth_state().access_token is None
    for text in (*seen, repr(result), result.message):
        assert "auth-code" not in text
        assert oauth.access_token not in text
        assert oauth.refresh_token not in text
    assert capsys.readouterr() == ("", "")


def test_sign_in_keyboard_interrupt_at_question_is_cancelled(
    env, monkeypatch, capsys,
):
    oauth = _install_fake_oauth(monkeypatch, pasted=KeyboardInterrupt())
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    seen = []

    result = sign_in(seen.append)

    assert result.ok is False
    assert result.signed_in is False
    assert result.cancelled is True
    assert "cancelled" in result.message.lower()
    assert oauth.exchanges == []
    assert oauth.load_oauth_state().access_token is None
    for text in (*seen, repr(result), result.message):
        assert oauth.access_token not in text
        assert oauth.refresh_token not in text
    assert capsys.readouterr() == ("", "")

def test_configured_model_choices_lists_configured_provider_models(env, monkeypatch):
    write_config(
        env,
        {
            "providers": {"openai": {"api_key": "sk-choice-1234567890"}},
        },
    )
    monkeypatch.setattr(
        models_step,
        "discover_models",
        lambda providers, force_refresh=False: [
            ModelInfo(
                provider="openai",
                id="good",
                full_string="openai/good",
                display_name="Good",
                context_window=128000,
            ),
        ],
    )
    monkeypatch.setattr(models_step, "_supports_tools", lambda model: True)

    choices = models_step.configured_model_choices()

    assert [choice.model for choice in choices] == ["openai/good"]
    assert choices[0].tools is True


def test_set_role_models_changes_only_the_chosen_roles(env):
    write_config(
        env,
        {
            "providers": {"openai": {"api_key": "sk-set-role-1234567890"}},
            "llm": {
                "coder": {"model": "openai/good"},
                "validator": {
                    "model": "openai/dead",
                    "models": ["openai/dead", "openai/other"],
                },
                "classifier": {"model": "openai/dead"},
            },
        },
    )

    result = models_step.set_role_models(
        {"validator": "openai/new", "classifier": "openai/new"},
    )

    assert result.ok is True
    assert result.changes == (
        ("validator", "openai/dead", "openai/new"),
        ("classifier", "openai/dead", "openai/new"),
    )
    assert result.config_path == str(env / "config.yml")
    config = read_config(env)
    assert config["llm"]["coder"]["model"] == "openai/good"
    assert config["llm"]["validator"]["model"] == "openai/new"
    assert config["llm"]["validator"]["models"] == ["openai/dead", "openai/other"]
    assert config["llm"]["classifier"]["model"] == "openai/new"


def test_set_role_models_writes_nothing_when_config_is_invalid(env):
    write_config(
        env,
        {
            "unexpected": True,
            "llm": {"validator": {"model": "openai/dead"}},
        },
    )
    before = (env / "config.yml").read_bytes()

    result = models_step.set_role_models({"validator": "openai/new"})

    assert result.ok is False
    assert result.findings
    assert "unexpected" in result.message
    assert (env / "config.yml").read_bytes() == before


def test_check_models_with_roles_checks_only_those_roles(
    env, monkeypatch, tmp_path, capsys,
):
    _isolate_check(monkeypatch, tmp_path)
    write_config(
        env,
        {
            "model": "openai/good",
            "providers": {"openai": {"api_key": "sk-good-key-1234567890"}},
        },
    )
    asked = []

    def canary(model, role="validator", completion_fn=None):
        asked.append((role, model))
        return None

    result = check_models(
        configured_models=lambda: [
            ("coder", "openai/good"),
            ("validator", "openai/new"),
            ("classifier", "openai/new"),
        ],
        canary_call=canary,
        roles=("validator",),
    )

    assert result.ok is True
    assert [role.role for role in result.roles] == ["validator"]
    assert asked == [("validator", "openai/new")]
    assert load_start().models_checked_at is None
    assert capsys.readouterr() == ("", "")


def test_remember_models_check_remembers_current_config(env):
    write_config(env, {"providers": {}})

    assert models_step.remember_models_check() is True

    memory = load_start()
    assert isinstance(memory.models_checked_at, float)
    assert memory.models_fingerprint == config_fingerprint()
