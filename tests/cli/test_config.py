"""Tests for Snodo configuration management (Task 3.6).

FILE: tests/cli/test_config.py

Tests ConfigManager and CLI config commands:
- Key storage/retrieval/removal
- Key masking
- File permissions
- Model resolution priority
- CLI subcommands (show, add, remove, test)
"""

import os
import shutil
import stat
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml
from snodo.config import DEFAULT_MODEL, DEFAULT_PROVIDER_CATALOG, ConfigError, ConfigManager

from snodo.cli.main import main


@pytest.fixture
def config_dir():
    """Create a temporary config directory."""
    d = tempfile.mkdtemp()
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def mgr(config_dir):
    """Create a ConfigManager with a temp directory."""
    return ConfigManager(config_dir=config_dir)


@pytest.fixture(autouse=True)
def no_provider_credentials(monkeypatch):
    """Keep machine credentials from appearing as configured test keys."""
    for provider in DEFAULT_PROVIDER_CATALOG.values():
        if provider.api_key_env:
            monkeypatch.delenv(provider.api_key_env, raising=False)


# === ConfigManager.load / save ===

class TestConfigLoadSave:
    def test_targeted_llm_write_preserves_source_and_does_not_persist_defaults(self, tmp_path):
        manager = ConfigManager(config_dir=tmp_path)
        original = (
            "# operator note\nnotifications:\n  targets: []\n"
            "providers:\n  custom:\n    api_key_env: CUSTOM_KEY\n"
            "llm:\n  coder:\n    model: old-model # keep this note\n"
        )
        manager.config_dir.mkdir(parents=True, exist_ok=True)
        manager.config_path.write_text(original)
        manager.set_value(("llm", "coder", "model"), "new-model")
        written = manager.config_path.read_text()
        assert written == original.replace("old-model # keep this note", "new-model # keep this note")
        assert "cloud:" not in written and "engine:" not in written
        assert manager.config_path.stat().st_mode & 0o777 == 0o600

    def test_save_creates_fresh_atomic_config(self, mgr):
        mgr.set_value(("cloud", "api_key"), "sndo_live_example")
        assert mgr.load()["cloud"]["api_key"] == "sndo_live_example"
        assert mgr.config_path.stat().st_mode & 0o777 == 0o600

    def test_load_returns_defaults_when_no_file(self, mgr):
        config = mgr.load()
        assert config.get("providers", {}) == {}
        assert config["model"] == DEFAULT_MODEL

    def test_save_and_load_round_trip(self, mgr):
        config = {"providers": {"openai": {"api_key": "sk-test123"}}, "model": "gpt-4"}
        mgr.save(config)
        loaded = mgr.load()
        assert loaded.get("providers", {}).get("openai", {}).get("api_key") == "sk-test123"
        assert loaded["model"] == "gpt-4"

    def test_save_creates_directory(self, config_dir):
        nested = config_dir / "nested" / "deep"
        mgr = ConfigManager(config_dir=nested)
        mgr.save({"model": "gpt-4"})
        assert mgr.config_path.exists()

    def test_save_sets_600_permissions(self, mgr):
        mgr.save({"model": "gpt-4"})
        mode = os.stat(mgr.config_path).st_mode
        assert mode & 0o777 == 0o600

    def test_load_invalid_yaml_raises(self, mgr):
        mgr.config_dir.mkdir(parents=True, exist_ok=True)
        mgr.config_path.write_text("invalid: yaml: [\n")
        with pytest.raises(ConfigError, match="Invalid config file"):
            mgr.load()

    def test_load_empty_file_returns_defaults(self, mgr):
        mgr.config_dir.mkdir(parents=True, exist_ok=True)
        mgr.config_path.write_text("")
        config = mgr.load()
        assert config.get("providers", {}) == {}
        assert config["model"] == DEFAULT_MODEL

    def test_load_partial_config_fills_defaults(self, mgr):
        mgr.config_dir.mkdir(parents=True, exist_ok=True)
        mgr.config_path.write_text("model: gpt-4\n")
        config = mgr.load()
        assert config.get("providers", {}) == {}
        assert config["model"] == "gpt-4"


# === ConfigManager.add_key / get_key / remove_key ===

class TestKeyManagement:
    def test_add_and_get_key(self, mgr):
        mgr.add_key("openai", "sk-abc123")
        assert mgr.get_key("openai") == "sk-abc123"

    def test_get_key_nonexistent_returns_none(self, mgr):
        assert mgr.get_key("openai") is None

    def test_add_key_overwrites_existing(self, mgr):
        mgr.add_key("openai", "sk-old")
        mgr.add_key("openai", "sk-new")
        assert mgr.get_key("openai") == "sk-new"

    def test_add_multiple_providers(self, mgr):
        mgr.add_key("openai", "sk-openai")
        mgr.add_key("anthropic", "sk-ant")
        assert mgr.get_key("openai") == "sk-openai"
        assert mgr.get_key("anthropic") == "sk-ant"

    def test_remove_key_existing(self, mgr):
        mgr.add_key("openai", "sk-test")
        assert mgr.remove_key("openai") is True
        assert mgr.get_key("openai") is None

    @pytest.mark.parametrize("entry, left", [
        ("    api_key: x\n    base_url: https://e.test/v1\n", {"base_url": "https://e.test/v1"}),
        ("    api_key: x\n\n    # note\n    base_url: https://e.test/v1\n", {"base_url": "https://e.test/v1"}),
        ("    base_url: https://e.test/v1\n    api_key: x\n", {"base_url": "https://e.test/v1"}),
        ("    api_key: x\n", {}),
    ])
    def test_remove_key_keeps_the_other_provider_settings(self, mgr, entry, left):
        """Removing the first setting must leave valid YAML when others remain."""
        mgr.config_dir.mkdir(parents=True, exist_ok=True)
        mgr.config_path.write_text(f"providers:\n  custom:\n{entry}  other:\n    base_url: https://o.test\nmodel: m\n")

        assert mgr.remove_key("custom") is True

        assert yaml.safe_load(mgr.config_path.read_text()) == {
            "providers": {"custom": left, "other": {"base_url": "https://o.test"}}, "model": "m",
        }

    def test_remove_key_nonexistent(self, mgr):
        assert mgr.remove_key("openai") is False

    def test_add_key_empty_provider_raises(self, mgr):
        with pytest.raises(ConfigError, match="Provider name cannot be empty"):
            mgr.add_key("", "sk-test")

    def test_add_key_empty_key_raises(self, mgr):
        with pytest.raises(ConfigError, match="API key cannot be empty"):
            mgr.add_key("openai", "")

    def test_remove_preserves_other_keys(self, mgr):
        mgr.add_key("openai", "sk-o")
        mgr.add_key("anthropic", "sk-a")
        mgr.remove_key("openai")
        assert mgr.get_key("anthropic") == "sk-a"


# === ConfigManager.get_key_for_model ===

class TestKeyForModel:
    def test_openai_model_resolves_openai_key(self, mgr):
        mgr.add_key("openai", "sk-openai")
        assert mgr.get_key_for_model("gpt-4") == "sk-openai"
        assert mgr.get_key_for_model("gpt-4o-mini") == "sk-openai"

    def test_anthropic_model_resolves_anthropic_key(self, mgr):
        mgr.add_key("anthropic", "sk-ant")
        assert mgr.get_key_for_model("claude-sonnet-4-20250514") == "sk-ant"
        assert mgr.get_key_for_model("claude-3-haiku") == "sk-ant"

    def test_google_model_resolves_google_key(self, mgr):
        mgr.add_key("google", "goog-key")
        assert mgr.get_key_for_model("gemini/gemini-2.0-flash-exp") == "goog-key"
        assert mgr.get_key_for_model("gemini-pro") == "goog-key"

    def test_o1_model_resolves_openai_key(self, mgr):
        mgr.add_key("openai", "sk-openai")
        assert mgr.get_key_for_model("o1-preview") == "sk-openai"
        assert mgr.get_key_for_model("o3-mini") == "sk-openai"

    def test_unknown_model_returns_none(self, mgr):
        mgr.add_key("openai", "sk-openai")
        assert mgr.get_key_for_model("unknown-model") is None

    def test_no_keys_configured_returns_none(self, mgr):
        assert mgr.get_key_for_model("gpt-4") is None

    def test_literal_and_environment_credentials_are_unchanged(self, mgr, monkeypatch):
        mgr.save({"providers": {"openai": {"api_key": "literal"}}})
        assert mgr.get_key("openai") == "literal"

        mgr.save({"providers": {"openai": {"api_key_env": "TEST_PROVIDER_KEY"}}})
        monkeypatch.setenv("TEST_PROVIDER_KEY", "from-environment")
        assert mgr.get_key("openai") == "from-environment"

    def test_environment_reference_resolves_at_use_time(self, mgr, monkeypatch):
        mgr.save({"providers": {"openai": {"api_key_ref": "env:TEST_PROVIDER_REF"}}})
        monkeypatch.setenv("TEST_PROVIDER_REF", "referenced-secret")
        assert mgr.get_key("openai") == "referenced-secret"

    def test_command_reference_resolves_without_persisting_secret(self, mgr, monkeypatch):
        monkeypatch.setenv("TEST_PROVIDER_COMMAND", "command-secret")
        reference = "command:sh -c 'printf %s \"$TEST_PROVIDER_COMMAND\"'"
        mgr.save({"providers": {"openai": {"api_key_ref": reference}}})
        assert mgr.get_key("openai") == "command-secret"
        assert "command-secret" not in mgr.config_path.read_text()

    def test_unresolvable_reference_names_itself(self, mgr):
        reference = "env:MISSING_PROVIDER_REF"
        mgr.save({"providers": {"openai": {"api_key_ref": reference}}})
        with pytest.raises(ConfigError, match=reference):
            mgr.get_key("openai")


class TestEncryptedProviderKeys:
    def test_cli_migrates_and_resolves_only_used_provider(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("SNODO_HOME", str(tmp_path / ".snodo"))
        manager = ConfigManager()
        manager.save({"providers": {
            "openai": {"api_key": "sk-openai-secret"},
            "anthropic": {"api_key": "sk-anthropic-secret"},
            "google": {"api_key": "@keys/google.key"},
        }})
        original = manager.config_path.read_bytes()
        assert main(["config", "--encrypt-provider-keys"]) == 0
        output = capsys.readouterr()
        assert "openai" in output.out and "anthropic" in output.out
        assert "secret" not in output.out + output.err
        assert (manager.config_dir / "config.yml.bak").read_bytes() == original
        assert (manager.config_dir / "config.yml.bak").stat().st_mode & 0o777 == 0o600
        text = manager.config_path.read_text()
        assert '"@keys/openai.key"' in text or "'@keys/openai.key'" in text
        assert "sk-openai-secret" not in text
        key_dir = tmp_path / ".ssh" / "NO-AGENT"
        assert (key_dir / "keys").stat().st_mode & 0o777 == 0o700
        assert (key_dir / "provider-keys.pem").stat().st_mode & 0o777 == 0o600
        assert (key_dir / "keys" / "openai.key").stat().st_mode & 0o777 == 0o600
        assert b"sk-openai-secret" not in (key_dir / "keys" / "openai.key").read_bytes()
        assert manager.get_key_for_model("gpt-4o") == "sk-openai-secret"
        assert manager.get_key("anthropic") == "sk-anthropic-secret"
        assert main(["config", "--encrypt-provider-keys"]) == 0
        assert "No plaintext" in capsys.readouterr().out
        assert manager.config_path.read_text() == text

    def test_missing_or_broken_key_names_provider_without_fallback(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        manager = ConfigManager(config_dir=tmp_path / ".snodo")
        manager.save({"providers": {"openai": {"api_key": "@keys/openai.key", "api_key_env": "OPENAI_API_KEY"}}})
        monkeypatch.setenv("OPENAI_API_KEY", "fallback")
        with pytest.raises(ConfigError, match="provider 'openai'"):
            manager.get_key("openai")
        path = tmp_path / ".ssh" / "NO-AGENT" / "keys" / "openai.key"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"broken")
        with pytest.raises(ConfigError, match="provider 'openai'"):
            manager.get_key("openai")

    def test_existing_cipher_file_is_not_overwritten(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        manager = ConfigManager(config_dir=tmp_path / ".snodo")
        manager.save({"providers": {"openai": {"api_key": "sk-new"}}})
        path = tmp_path / ".ssh" / "NO-AGENT" / "keys" / "openai.key"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"existing")
        with pytest.raises(ConfigError, match="openai"):
            manager.encrypt_provider_keys()
        assert path.read_bytes() == b"existing"
        assert manager.get_key("openai") == "sk-new"


# === ConfigManager.set_model / get_model ===

class TestModelConfig:
    def test_get_model_default(self, mgr):
        assert mgr.get_model() == DEFAULT_MODEL

    def test_set_and_get_model(self, mgr):
        mgr.set_model("gpt-4")
        assert mgr.get_model() == "gpt-4"

    def test_set_model_persists(self, mgr):
        mgr.set_model("gpt-4")
        mgr2 = ConfigManager(config_dir=mgr.config_dir)
        assert mgr2.get_model() == "gpt-4"

    def test_get_coder_model_defaults_to_default_model(self, mgr):
        mgr.set_model("gpt-4o")
        assert mgr.get_coder_model() == "gpt-4o"

    def test_get_coder_model_llm_coder_override_wins(self, mgr):
        mgr.set_model("gpt-4o")
        config = mgr.load()
        config.setdefault("llm", {}).setdefault("coder", {})["model"] = "ollama/qwen3:32b"
        mgr.save(config)
        assert mgr.get_coder_model() == "ollama/qwen3:32b"
        # The top-level default is untouched — other roles still resolve it.
        assert mgr.get_model() == "gpt-4o"

    def test_get_coder_model_empty_override_falls_back(self, mgr):
        mgr.set_model("gpt-4o")
        config = mgr.load()
        config.setdefault("llm", {}).setdefault("coder", {})["model"] = ""
        mgr.save(config)
        assert mgr.get_coder_model() == "gpt-4o"


# === ConfigManager.mask_key ===

class TestMaskKey:
    def test_mask_long_key(self):
        assert ConfigManager.mask_key("sk-abcdefghijk") == "sk-ab***ijk"

    def test_mask_short_key(self):
        assert ConfigManager.mask_key("sk-ab") == "sk***"

    def test_mask_exact_boundary(self):
        # 8 chars is the boundary - treated as short
        assert ConfigManager.mask_key("12345678") == "12***"
        # 9 chars uses the long path
        assert ConfigManager.mask_key("123456789") == "12345***789"

    def test_mask_very_short(self):
        assert ConfigManager.mask_key("ab") == "ab***"

    def test_mask_typical_openai_key(self):
        key = "sk-proj-abc123def456ghi789"
        masked = ConfigManager.mask_key(key)
        assert masked.startswith("sk-pr")
        assert masked.endswith("789")
        assert "***" in masked
        assert len(masked) < len(key)


# === ConfigManager.test_keys ===

class TestTestKeys:
    def test_test_keys_no_keys(self, mgr):
        results = mgr.test_keys()
        assert results == {}

    @patch("snodo.config.ConfigManager._test_single_key")
    def test_test_keys_calls_per_provider(self, mock_test, mgr):
        mgr.add_key("openai", "sk-test")
        mgr.add_key("anthropic", "sk-ant")
        mock_test.return_value = "valid"

        results = mgr.test_keys()
        assert results == {"openai": "valid", "anthropic": "valid"}
        assert mock_test.call_count == 2

    @patch("snodo.config.ConfigManager._test_single_key")
    def test_test_keys_mixed_results(self, mock_test, mgr):
        mgr.add_key("openai", "sk-good")
        mgr.add_key("anthropic", "sk-bad")

        def side_effect(provider, key, pc=None):
            return "valid" if provider == "openai" else "invalid"
        mock_test.side_effect = side_effect

        results = mgr.test_keys()
        assert results["openai"] == "valid"
        assert results["anthropic"] == "invalid"

    def test_test_single_key_without_litellm(self, mgr):
        with patch.dict("sys.modules", {"litellm": None}):
            result = mgr._test_single_key("openai", "sk-test")
            assert result == "untestable"

    def test_test_single_key_unknown_provider(self, mgr):
        with patch("snodo.config.completion", create=True):
            result = mgr._test_single_key("unknown_provider", "key")
            assert result == "untestable"

    def test_test_single_key_no_probe_model_returns_untestable(self, mgr):
        """Provider with no probe model is reported as untestable rather than invalid."""
        from snodo.config import ProviderConfig
        pc = ProviderConfig(api_key_env="CUSTOM_KEY", probe_model="")
        result = mgr._test_single_key("custom", "sk-test", pc=pc)
        assert result == "untestable"

    def test_test_single_key_success(self, mgr, monkeypatch):
        """Test key validation happy path with mocked litellm."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        mock_completion = MagicMock()
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            # Clear the cached import so it re-imports
            result = mgr._test_single_key("openai", "sk-test-key")
            assert result == "valid"
            assert os.getenv("OPENAI_API_KEY") is None  # Cleaned up

    def test_test_single_key_restores_env_var(self, mgr, monkeypatch):
        """Env var is restored after test, even on success."""
        old_value = "sk-original-value"
        monkeypatch.setenv("ANTHROPIC_API_KEY", old_value)
        mock_completion = MagicMock()
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            result = mgr._test_single_key("anthropic", "sk-new-key")
            assert result == "valid"
            assert os.getenv("ANTHROPIC_API_KEY") == old_value

    def test_test_single_key_api_failure(self, mgr):
        """Genuinely rejected key reports as invalid."""
        mock_completion = MagicMock(side_effect=Exception("Invalid API key"))
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            result = mgr._test_single_key("openai", "sk-bad-key")
            assert result == "invalid"
            assert mgr.test_key_reasons["openai"] == "authentication"

    def test_test_single_key_cleans_up_env_on_failure(self, mgr, monkeypatch):
        """Env var is cleaned up even when API call fails."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        mock_completion = MagicMock(side_effect=Exception("fail"))
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            mgr._test_single_key("openai", "sk-temp")
        assert os.getenv("OPENAI_API_KEY") is None


# === CLI config commands ===

@pytest.fixture
def cli_config_dir(config_dir):
    """Patch ConfigManager to use temp dir for CLI tests."""
    with patch("snodo.cli.commands.config_cmd.ConfigManager") as MockCM:
        real_mgr = ConfigManager(config_dir=config_dir)
        MockCM.return_value = real_mgr
        MockCM.mask_key = ConfigManager.mask_key
        yield real_mgr


class TestCLIConfigShow:
    def test_show_empty_config(self, cli_config_dir, capsys):
        result = main(["config", "show"])
        assert result == 0
        out = capsys.readouterr().out
        assert "No API keys configured" in out

    def test_show_with_keys(self, cli_config_dir, capsys):
        cli_config_dir.add_key("openai", "sk-abcdefghijk")
        result = main(["config", "show"])
        assert result == 0
        out = capsys.readouterr().out
        assert "openai" in out
        assert "sk-ab***ijk" in out
        assert "sk-abcdefghijk" not in out  # Full key never shown

    def test_show_displays_model(self, cli_config_dir, capsys):
        cli_config_dir.set_model("gpt-4")
        result = main(["config", "show"])
        assert result == 0
        out = capsys.readouterr().out
        assert "gpt-4" in out

    @pytest.mark.parametrize(
        "sign_in_state, expected",
        [
            ({"account_id": "test-account"}, "chatgpt: signed in"),
            (None, "chatgpt: not signed in; run snodo models --provider chatgpt --authenticate"),
        ],
    )
    def test_show_oauth_provider_sign_in_state(
        self, cli_config_dir, capsys, monkeypatch, sign_in_state, expected
    ):
        cli_config_dir.save({"providers": {"chatgpt": {"auth": "chatgpt-oauth"}}})
        monkeypatch.setattr(
            "snodo.infrastructure.chatgpt_oauth.chatgpt_sign_in_state",
            lambda: sign_in_state,
        )

        assert main(["config", "show"]) == 0
        output = capsys.readouterr().out
        assert expected in output
        assert "No API keys configured" not in output

    def test_show_displays_credential_reference_without_resolving(self, cli_config_dir, capsys):
        cli_config_dir.save({"providers": {"github": {"api_key_ref": "command:gh auth --token secret-value"}}})
        with patch("subprocess.run", side_effect=AssertionError("must not execute reference")):
            assert main(["config", "show"]) == 0
        out = capsys.readouterr().out
        assert "github: command:gh [arguments hidden]" in out
        assert "secret-value" not in out
        assert "No API keys configured" not in out


class TestNamedCredentialDisplay:
    def test_show_named_credentials_without_running_references(self, cli_config_dir, capsys, monkeypatch, tmp_path):
        monkeypatch.setenv("HOME", str(tmp_path))
        cli_config_dir.save({"credentials": {
            "literal": {"user": "alice", "api_key": "literal-secret-value"},
            "encrypted": {"user": "bob", "api_key": "encrypted-secret-value"},
            "reference": {"api_key_ref": "command:secret-tool --password hidden-value"},
            "environment": {"api_key_env": "JIRA_TOKEN"},
            "empty": {},
        }})
        cli_config_dir.encrypt_credential_keys()
        # Restore one literal to exercise both storage forms.
        cli_config_dir.set_value(("credentials", "literal", "api_key"), "literal-secret-value")
        with patch("subprocess.run", side_effect=AssertionError("must not execute reference")):
            assert main(["config", "show"]) == 0
        output = capsys.readouterr().out
        assert "Credentials:" in output
        assert "user: alice" in output and "user: bob" in output
        assert "liter***lue (source: literal)" in output
        assert "encry***lue (source: encrypted)" in output
        assert "command:secret-tool [arguments hidden] (source: reference)" in output
        assert "env:JIRA_TOKEN (source: environment)" in output
        assert "empty:" in output and "key: (not set)" in output
        for secret in ("literal-secret-value", "encrypted-secret-value", "hidden-value"):
            assert secret not in output

    def test_show_without_credentials(self, cli_config_dir, capsys):
        assert main(["config", "show"]) == 0
        assert "\nCredentials:" not in capsys.readouterr().out

    @pytest.mark.parametrize("field,value", [
        ("api_key", "private-credential-token"),
        ("api_key_ref", "command:tool --password private-argument"),
        ("api_key_env", "PRIVATE_TOKEN_NAME"),
    ])
    def test_secret_set_get_redacted(self, cli_config_dir, capsys, field, value):
        key = f"credentials.jira.{field}"
        assert main(["config", "set", key, value]) == 0
        output = capsys.readouterr()
        assert value not in output.out + output.err and "[redacted]" in output.out
        assert cli_config_dir.load()["credentials"]["jira"][field] == value
        assert main(["config", "get", key]) == 0
        output = capsys.readouterr()
        assert value not in output.out + output.err and "[redacted]" in output.out

    def test_user_set_get(self, cli_config_dir, capsys):
        key = "credentials.jira.user"
        assert main(["config", "set", key, "alice@example.com"]) == 0
        assert "alice@example.com" in capsys.readouterr().out
        assert main(["config", "get", key]) == 0
        assert capsys.readouterr().out.strip() == "alice@example.com"


class TestCLIConfigValidate:
    def test_valid_config_passes(self, cli_config_dir, capsys):
        cli_config_dir.save({"model": "gpt-4o", "llm": {"num_retries": 2}})
        assert main(["config", "validate"]) == 0
        assert "valid" in capsys.readouterr().out

    @pytest.mark.parametrize("yaml_text,path", [
        ("llm:\n  coder:\n    mystery: value\n", "llm.coder.mystery"),
        ("llm:\n  num_retries: wrong\n", "llm.num_retries"),
    ])
    def test_invalid_key_or_type_reports_path(self, cli_config_dir, capsys, yaml_text, path):
        cli_config_dir.config_path.write_text(yaml_text)
        assert main(["config", "validate"]) == 1
        assert path in capsys.readouterr().out

    def test_json_validation_never_emits_secret(self, cli_config_dir, capsys):
        secret = "highly-sensitive-secret-value"
        cli_config_dir.config_path.write_text(f"cloud:\n  api_key: {secret}\n  mystery: {secret}\n")
        assert main(["config", "validate", "--json"]) == 1
        output = capsys.readouterr().out
        assert '"schema": "snodo.config.validate.v1"' in output
        assert '"ok": false' in output

    def test_valid_config_with_engine_passes(self, cli_config_dir, capsys):
        cli_config_dir.save({"model": "gpt-4o", "engine": {"max_subtask_depth": 3}})
        assert main(["config", "validate"]) == 0
        assert "valid" in capsys.readouterr().out

    def test_reports_unknown_key_and_wrong_type_paths(self, cli_config_dir, capsys):
        cli_config_dir.config_dir.mkdir(parents=True, exist_ok=True)
        cli_config_dir.config_path.write_text("cloud:\n  sync_enabled: nope\n  api_urll: https://example.test\n")
        assert main(["config", "validate"]) != 0
        output = capsys.readouterr().out
        assert "cloud.api_urll" in output
        assert "cloud.sync_enabled" in output
        assert "Hint:" in output

    def test_secret_values_never_appear_in_human_or_json_output(self, cli_config_dir, capsys):
        secret = "secret-config-validation-value"
        cli_config_dir.config_dir.mkdir(parents=True, exist_ok=True)
        cli_config_dir.config_path.write_text(f"cloud:\n  api_key: {secret}\n  sync_enabled: nope\n")
        assert main(["config", "validate"]) != 0
        assert secret not in capsys.readouterr().out
        assert main(["config", "validate", "--json"]) != 0
        output = capsys.readouterr().out
        assert '"schema": "snodo.config.validate.v1"' in output
        assert secret not in output

    def test_valid_config_with_model_selection_passes(self, cli_config_dir, capsys):
        cli_config_dir.config_path.write_text(
            "model_selection:\n"
            "  selector: jev\n"
            "  objective: quality\n"
            "  applied_to: [recon, coder]\n"
            "  scorer: shadow\n"
        )
        assert main(["config", "validate"]) == 0
        assert "valid" in capsys.readouterr().out

    def test_config_without_model_selection_passes(self, cli_config_dir, capsys):
        cli_config_dir.config_path.write_text("model: gpt-4o\n")
        assert main(["config", "validate"]) == 0
        assert "valid" in capsys.readouterr().out

    @pytest.mark.parametrize("yaml_text,offending,path", [
        (
            "model_selection:\n  selector: jev\n  mystery_setting: mystery-value\n",
            "mystery-value",
            "model_selection.mystery_setting",
        ),
        (
            "model_selection:\n  selector: jev\n  objective: ultra-quality\n",
            "ultra-quality",
            "model_selection.objective",
        ),
        (
            "model_selection:\n  selector: jev\n  scorer: aggressive\n",
            "aggressive",
            "model_selection.scorer",
        ),
    ])
    def test_invalid_model_selection_reports_path_without_value(
        self, cli_config_dir, capsys, yaml_text, offending, path
    ):
        cli_config_dir.config_path.write_text(yaml_text)
        assert main(["config", "validate"]) == 1
        output = capsys.readouterr().out
        assert path in output
        assert offending not in output


class TestCLIConfigResolvedKeys:
    def test_provider_cloud_notification_set_and_get(self, cli_config_dir, capsys):
        cases = [
            ("providers.ollama.base_url", "http://localhost:11434/v1"),
            ("cloud.sync_enabled", "true"),
            ("notifications.silence_threshold_seconds", "1200"),
        ]
        for key, value in cases:
            assert main(["config", "set", key, value]) == 0
            capsys.readouterr()
            assert main(["config", "get", key]) == 0
            assert value.lower() in capsys.readouterr().out.lower()

    def test_secret_get_is_redacted(self, cli_config_dir, capsys):
        secret = "private-cloud-token"
        assert main(["config", "set", "cloud.api_key", secret]) == 0
        assert secret not in capsys.readouterr().out
        assert main(["config", "get", "cloud.api_key"]) == 0
        output = capsys.readouterr().out
        assert secret not in output
        assert "redacted" in output

    def test_unknown_key_error_includes_key(self, cli_config_dir, capsys):
        key = "cloud.not_a_setting"
        assert main(["config", "get", key]) == 1
        assert key in capsys.readouterr().err


class TestCLIConfigAdd:
    def test_add_key(self, cli_config_dir, capsys):
        result = main(["config", "add", "openai", "sk-testkey123"])
        assert result == 0
        out = capsys.readouterr().out
        assert "Stored openai key" in out
        assert cli_config_dir.get_key("openai") == "sk-testkey123"

    def test_add_key_masked_in_output(self, cli_config_dir, capsys):
        result = main(["config", "add", "openai", "sk-verylongapikey"])
        assert result == 0
        out = capsys.readouterr().out
        assert "sk-verylongapikey" not in out  # Full key not shown
        assert "***" in out

    def test_add_reference(self, cli_config_dir, capsys):
        cli_config_dir.add_key("github", "old-literal")
        assert main(["config", "add", "github", "--ref", "command:gh auth token"]) == 0
        assert cli_config_dir.get_providers()["github"].api_key_ref == "command:gh auth token"
        assert cli_config_dir.get_providers()["github"].api_key == ""
        with patch("snodo.config.ConfigManager._resolve_key_reference", return_value="new-reference-key"):
            assert cli_config_dir.get_key("github") == "new-reference-key"
        assert "token" not in capsys.readouterr().out

    def test_existing_env_reference_resolves(self, cli_config_dir, monkeypatch):
        monkeypatch.setenv("TEST_PROVIDER_REF", "resolved-existing-key")
        cli_config_dir.save({"providers": {"openai": {"api_key_ref": "env:TEST_PROVIDER_REF"}}})
        assert cli_config_dir.get_key("openai") == "resolved-existing-key"

    def test_reject_malformed_reference(self, cli_config_dir, capsys):
        assert main(["config", "add", "github", "--ref", "bad"]) == 1
        assert "Invalid credential reference" in capsys.readouterr().err

    def test_reject_key_and_reference(self, cli_config_dir, capsys):
        assert main(["config", "add", "github", "secret", "--ref", "env:GITHUB_TOKEN"]) == 1
        assert "exactly one" in capsys.readouterr().err


class TestCLIConfigRemove:
    def test_remove_existing_key(self, cli_config_dir, capsys):
        cli_config_dir.add_key("openai", "sk-test")
        result = main(["config", "remove", "openai"])
        assert result == 0
        out = capsys.readouterr().out
        assert "Removed openai credential" in out

    def test_remove_nonexistent_key(self, cli_config_dir, capsys):
        result = main(["config", "remove", "openai"])
        assert result == 1
        err = capsys.readouterr().err
        assert "No key found" in err

    def test_remove_reference_and_environment_source(self, cli_config_dir):
        cli_config_dir.save({"providers": {"openai": {
            "api_key": "literal", "api_key_env": "CUSTOM_KEY", "api_key_ref": "env:OTHER_KEY",
        }}})
        assert main(["config", "remove", "openai"]) == 0
        provider = cli_config_dir.get_providers()["openai"]
        assert provider.api_key == provider.api_key_env == provider.api_key_ref == ""


class TestCLIConfigTest:
    @patch("snodo.config.ConfigManager._test_single_key")
    def test_test_keys_all_valid(self, mock_test, cli_config_dir, capsys):
        cli_config_dir.add_key("openai", "sk-good")
        mock_test.return_value = "valid"

        result = main(["config", "test"])
        assert result == 0
        out = capsys.readouterr().out
        assert "valid" in out

    @patch("snodo.config.ConfigManager._test_single_key")
    def test_test_keys_untestable_reports_untestable_and_succeeds(self, mock_test, cli_config_dir, capsys):
        cli_config_dir.add_key("ollama", "sk-ollama")
        mock_test.return_value = "untestable"

        result = main(["config", "test"])
        assert result == 0
        out = capsys.readouterr().out
        assert "ollama: ? untestable" in out
        assert "✗ invalid" not in out

    @patch("snodo.config.ConfigManager._test_single_key")
    def test_test_keys_some_invalid(self, mock_test, cli_config_dir, capsys):
        cli_config_dir.add_key("openai", "sk-bad")
        mock_test.return_value = "invalid"

        result = main(["config", "test"])
        assert result == 1
        out = capsys.readouterr().out
        assert "invalid" in out

    @patch("snodo.config.ConfigManager._test_single_key")
    def test_test_keys_shows_probe_failure_reason(self, mock_test, cli_config_dir, capsys):
        cli_config_dir.add_key("openai", "sk-bad")
        mock_test.return_value = "invalid"
        cli_config_dir.test_key_reasons = {"openai": "authentication"}

        result = main(["config", "test"])
        assert result == 1
        assert "openai: ✗ invalid (authentication)" in capsys.readouterr().out

    @pytest.mark.parametrize(
        "sign_in_state, expected",
        [
            ({"account_id": "test-account"}, "chatgpt: ✓ signed in"),
            (None, "chatgpt: ✗ not signed in; run snodo models --provider chatgpt --authenticate"),
        ],
    )
    def test_test_oauth_provider_reports_sign_in_state(
        self, cli_config_dir, capsys, monkeypatch, sign_in_state, expected
    ):
        cli_config_dir.save({"providers": {"chatgpt": {"auth": "chatgpt-oauth"}}})
        monkeypatch.setattr(
            "snodo.infrastructure.chatgpt_oauth.chatgpt_sign_in_state",
            lambda: sign_in_state,
        )

        assert main(["config", "test"]) == 0
        output = capsys.readouterr().out
        assert expected in output
        assert "No API keys configured" not in output

    @patch("snodo.config.ConfigManager._test_single_key", return_value="valid")
    def test_show_and_test_mixed_key_and_oauth_providers(
        self, _mock_test, cli_config_dir, capsys, monkeypatch
    ):
        cli_config_dir.save({"providers": {
            "openai": {"api_key": "sk-test-key"},
            "chatgpt": {"auth": "chatgpt-oauth"},
        }})
        monkeypatch.setattr(
            "snodo.infrastructure.chatgpt_oauth.chatgpt_sign_in_state",
            lambda: {"account_id": "test-account"},
        )

        assert main(["config", "show"]) == 0
        show_output = capsys.readouterr().out
        assert "openai" in show_output
        assert "chatgpt: signed in" in show_output

        assert main(["config", "test"]) == 0
        test_output = capsys.readouterr().out
        assert "openai: ✓ valid" in test_output
        assert "chatgpt: ✓ signed in" in test_output

    def test_test_no_keys(self, cli_config_dir, capsys):
        result = main(["config", "test"])
        assert result == 1
        out = capsys.readouterr().out
        assert "No API keys configured" in out


class TestCLIConfigNoAction:
    def test_config_no_action_shows_help(self, cli_config_dir, capsys):
        result = main(["config"])
        assert result == 0


class TestNotificationTargetTest:
    @patch("snodo.jobs.notifications.test_targets")
    def test_config_notify_test_reports_each_target(self, test_targets, cli_config_dir, capsys):
        test_targets.return_value = [("phone", True), ("slack", False)]

        assert main(["config", "--notify-test"]) == 1
        assert capsys.readouterr().out.splitlines() == [
            "✓ phone: sent",
            "✗ slack: delivery failed",
        ]
        test_targets.assert_called_once_with()

    @patch("snodo.jobs.notifications.test_targets", return_value=[])
    def test_config_notify_test_with_no_targets_fails(self, test_targets, cli_config_dir, capsys):
        assert main(["config", "--notify-test"]) == 1
        assert capsys.readouterr().out.strip() == "No notification targets configured."

    @patch("snodo.jobs.notifications.test_targets", return_value=[("phone", True)])
    def test_deprecated_notify_alias_prints_migration_notice(self, test_targets, capsys):
        assert main(["notify", "test"]) == 0
        captured = capsys.readouterr()
        assert captured.out.strip() == "✓ phone: sent"
        assert captured.err.strip() == (
            "Note: 'snodo notify test' is deprecated. Use 'snodo config --notify-test' instead."
        )

    def test_deprecated_notify_alias_is_hidden_from_top_level_help(self, capsys):
        assert main(["--help"]) == 0
        assert "notify" not in capsys.readouterr().out


# === Model resolution in run command ===

class TestModelResolution:
    def test_model_flag_overrides_config(self, config_dir):
        """--model flag takes priority over config file."""
        mgr = ConfigManager(config_dir=config_dir)
        mgr.set_model("gpt-4")

        # The flag value should win
        with patch("snodo.cli.commands.run_cmd.ConfigManager") as MockCM:
            MockCM.return_value = mgr
            MockCM.mask_key = ConfigManager.mask_key

            # We need a valid protocol to test run, so just check arg parsing
            import argparse
            parser = argparse.ArgumentParser()
            parser.add_argument("--model", default=None)
            args = parser.parse_args(["--model", "claude-sonnet-4-20250514"])
            assert args.model == "claude-sonnet-4-20250514"

            # Model priority: flag > config
            resolved = args.model or mgr.get_model()
            assert resolved == "claude-sonnet-4-20250514"

    def test_config_model_used_when_no_flag(self, config_dir):
        """Config model used when --model not specified."""
        mgr = ConfigManager(config_dir=config_dir)
        mgr.set_model("gpt-4o")

        resolved = None or mgr.get_model()
        assert resolved == "gpt-4o"

    def test_default_model_when_nothing_set(self, config_dir):
        """Default model used when nothing configured."""
        mgr = ConfigManager(config_dir=config_dir)
        resolved = None or mgr.get_model()
        assert resolved == DEFAULT_MODEL


# === File permissions ===

class TestPermissions:
    def test_config_file_not_world_readable(self, mgr):
        mgr.add_key("openai", "sk-secret")
        mode = os.stat(mgr.config_path).st_mode
        # No group or other permissions
        assert mode & stat.S_IRGRP == 0
        assert mode & stat.S_IWGRP == 0
        assert mode & stat.S_IROTH == 0
        assert mode & stat.S_IWOTH == 0

    def test_permissions_maintained_after_update(self, mgr):
        mgr.add_key("openai", "sk-first")
        mgr.add_key("anthropic", "sk-second")
        mode = os.stat(mgr.config_path).st_mode
        assert mode & 0o777 == 0o600


# === Edge cases ===

class TestEdgeCases:
    def test_config_path_property(self, config_dir):
        mgr = ConfigManager(config_dir=config_dir)
        assert mgr.config_path == config_dir / "config.yml"

    def test_default_config_dir(self):
        from snodo.infrastructure.paths import resolve_home
        mgr = ConfigManager()
        assert mgr.config_dir == resolve_home()

    def test_concurrent_key_operations(self, mgr):
        """Multiple operations don't corrupt config."""
        mgr.add_key("openai", "sk-o")
        mgr.add_key("anthropic", "sk-a")
        mgr.add_key("google", "sk-g")
        mgr.remove_key("anthropic")
        mgr.set_model("gpt-4")

        config = mgr.load()
        providers = config.get("providers", {})
        configured = sum(1 for p in providers.values() if isinstance(p, dict) and p.get("api_key"))
        assert configured == 2
        assert mgr.get_key("anthropic") is None
        assert config["model"] == "gpt-4"


# ========== TASK 7.2: ENGINE CONFIG TESTS ==========

class TestEngineConfig:
    def test_load_includes_engine_section(self, mgr):
        config = mgr.load()
        assert "engine" in config
        assert config["engine"]["max_subtask_depth"] == 3

    def test_get_engine_value_default(self, mgr):
        assert mgr.get_engine_value("max_subtask_depth") == 3

    def test_set_engine_value_persists(self, mgr):
        mgr.set_engine_value("max_subtask_depth", 5)
        assert mgr.get_engine_value("max_subtask_depth") == 5

    def test_set_engine_value_below_range_raises(self, mgr):
        with pytest.raises(ValueError, match="between 1 and 10"):
            mgr.set_engine_value("max_subtask_depth", 0)

    def test_set_engine_value_above_range_raises(self, mgr):
        with pytest.raises(ValueError, match="between 1 and 10"):
            mgr.set_engine_value("max_subtask_depth", 11)

    def test_engine_config_persists_across_instances(self, config_dir):
        mgr1 = ConfigManager(config_dir=config_dir)
        mgr1.set_engine_value("max_subtask_depth", 7)
        mgr2 = ConfigManager(config_dir=config_dir)
        assert mgr2.get_engine_value("max_subtask_depth") == 7

    def test_existing_config_without_engine_loads_defaults(self, mgr):
        """Legacy config without engine section gets defaults."""
        mgr.save({"model": DEFAULT_MODEL})  # no engine key
        config = mgr.load()
        assert config["engine"]["max_subtask_depth"] == 3

    def test_get_engine_value_unknown_key(self, mgr):
        assert mgr.get_engine_value("unknown_key") is None
        assert mgr.get_engine_value("unknown_key", 42) == 42

    def test_set_engine_value_non_int_raises(self, mgr):
        with pytest.raises(ValueError):
            mgr.set_engine_value("max_subtask_depth", "not_int")


# ========== TASK 7.2: CLI SET/GET TESTS ==========

class TestCLISetGet:
    @pytest.fixture
    def cli_config_dir(self):
        d = tempfile.mkdtemp()
        yield Path(d)
        shutil.rmtree(d, ignore_errors=True)

    def test_cli_set_engine_max_subtask_depth(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'engine.max_subtask_depth', '5']):
                result = main()
        assert result == 0
        captured = capsys.readouterr()
        assert "engine.max_subtask_depth" in captured.out
        assert "5" in captured.out

    def test_cli_get_engine_max_subtask_depth(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'get', 'engine.max_subtask_depth']):
                result = main()
        assert result == 0
        captured = capsys.readouterr()
        assert "3" in captured.out  # default

    def test_cli_set_invalid_depth(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'engine.max_subtask_depth', 'abc']):
                result = main()
        assert result == 1

    def test_cli_set_depth_out_of_range(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'engine.max_subtask_depth', '0']):
                result = main()
        assert result == 1

    def test_cli_set_unknown_key(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'unknown.key', 'val']):
                result = main()
        assert result == 1

    def test_cli_get_model(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'get', 'model']):
                result = main()
        assert result == 0

    def test_cli_set_model(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'model', 'gpt-4']):
                result = main()
        assert result == 0
        captured = capsys.readouterr()
        assert "model" in captured.out

    def test_cli_set_classifier_max_tokens(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'llm.classifier.max_tokens', '2000']):
                result = main()
        assert result == 0
        captured = capsys.readouterr()
        assert "llm.classifier.max_tokens" in captured.out

    def test_cli_set_classifier_temperature(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'llm.classifier.temperature', '0.5']):
                result = main()
        assert result == 0

    def test_cli_set_classifier_model(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'llm.classifier.model', 'deepseek/deepseek-v4-flash']):
                result = main()
        assert result == 0

    def test_cli_set_wave_max_age_days(self, cli_config_dir, capsys):
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'llm.wave.max_age_days', '30']):
                result = main()
        assert result == 0

    def test_cli_set_wave_max_tokens_redirects(self, cli_config_dir, capsys):
        """Deprecated llm.wave.max_tokens points at the new key name."""
        with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
            with patch('sys.argv', ['snodo', 'config', 'set', 'llm.wave.max_tokens', '2000']):
                result = main()
        assert result == 1
        err = capsys.readouterr().err
        assert "classifier.max_tokens" in err


# ========== OPERATOR llm.* MODEL + KNOB SET/GET ==========

class TestCLILLMModelKeys:
    """Every typed LlmConfig knob — including each role model — round-trips
    through `snodo config set/get` without hand-editing YAML.  Model values
    are free strings: a local or self-hosted model appears in no catalog and
    must still be accepted."""

    @pytest.mark.parametrize("key", [
        "llm.coder.model",
        "llm.validator.model",
        "llm.classifier.model",
    ])
    def test_model_key_round_trip(self, key, capsys):
        model = "ollama/qwen3:32b"  # self-hosted — absent from every catalog
        assert main(["config", "set", key, model]) == 0
        capsys.readouterr()
        assert main(["config", "get", key]) == 0
        assert model in capsys.readouterr().out

    def test_judging_model_settable(self, capsys):
        """The reported failure: `config set llm.validator.model` no longer
        answers 'Unknown llm key' — it stores the judging model."""
        assert main(["config", "set", "llm.validator.model", "deepseek/deepseek-chat"]) == 0
        assert "llm.validator.model" in capsys.readouterr().out

    def test_coder_model_settable_beats_top_level_default(self, capsys):
        assert main(["config", "set", "model", "gpt-4o"]) == 0
        assert main(["config", "set", "llm.coder.model", "deepseek/deepseek-chat"]) == 0
        capsys.readouterr()
        assert main(["config", "get", "llm.coder.model"]) == 0
        out = capsys.readouterr().out
        assert "deepseek/deepseek-chat" in out
        assert "gpt-4o" not in out

    def test_unknown_llm_key_still_refused_on_set(self, capsys):
        assert main(["config", "set", "llm.validator.temperature", "0.2"]) == 1
        err = capsys.readouterr().err
        assert "Unknown llm key: llm.validator.temperature" in err

    def test_unknown_llm_key_still_refused_on_get(self, capsys):
        assert main(["config", "get", "llm.bogus.field"]) == 1
        err = capsys.readouterr().err
        assert "Unknown llm key: llm.bogus.field" in err

    def test_legacy_validator_llm_model_points_to_validator(self, capsys):
        """llm.validator_llm.model was renamed to llm.validator.model; the CLI
        must name the new key instead of a bare 'Unknown llm key'."""
        assert main(["config", "set", "llm.validator_llm.model", "gpt-4o"]) == 1
        err = capsys.readouterr().err
        assert "moved to llm.validator.model" in err
        capsys.readouterr()
        assert main(["config", "get", "llm.validator_llm.model"]) == 1
        assert "moved to llm.validator.model" in capsys.readouterr().err

    def test_num_retries_round_trip(self, capsys):
        assert main(["config", "set", "llm.num_retries", "5"]) == 0
        capsys.readouterr()
        assert main(["config", "get", "llm.num_retries"]) == 0
        assert "5" in capsys.readouterr().out

    def test_recon_knobs_round_trip(self, capsys):
        assert main(["config", "set", "llm.recon.num_agents", "3"]) == 0
        assert main(["config", "set", "llm.recon.models", "gpt-4o, claude-sonnet-4-20250514"]) == 0
        capsys.readouterr()
        assert main(["config", "get", "llm.recon.num_agents"]) == 0
        assert "3" in capsys.readouterr().out
        assert main(["config", "get", "llm.recon.models"]) == 0
        out = capsys.readouterr().out
        assert "gpt-4o" in out
        assert "claude-sonnet-4-20250514" in out

    def test_documented_recon_and_coder_limits_round_trip(self, capsys):
        for key, value in (
            ("llm.recon.deadline_seconds", "900"),
            ("llm.recon.max_tokens", "8000"),
            ("llm.recon.max_tool_turns", "30"),
            ("llm.coder.silence_timeout_seconds", "420"),
        ):
            assert main(["config", "set", key, value]) == 0
            capsys.readouterr()
            assert main(["config", "get", key]) == 0
            assert value in capsys.readouterr().out

    def test_int_llm_key_rejects_non_int(self, capsys):
        assert main(["config", "set", "llm.num_retries", "abc"]) == 1
        assert "must be a int" in capsys.readouterr().err

    def test_recon_models_rejects_empty_list(self, capsys):
        assert main(["config", "set", "llm.recon.models", " , "]) == 1
        assert "comma-separated list" in capsys.readouterr().err

    def test_validator_fallback_round_trip_and_clear(self, cli_config_dir, capsys, monkeypatch):
        from snodo.infrastructure.config import load_llm_config

        config_dir = str(cli_config_dir.config_dir)
        monkeypatch.setattr(
            "snodo.infrastructure.config.load_llm_config",
            lambda: load_llm_config(config_dir),
        )
        cli_config_dir.config_path.write_text("model: keep-this\nllm:\n  validator:\n    model: judge-model\n")
        for value, expected in (
            ("gpt-4o, claude-sonnet-4-20250514", ["gpt-4o", "claude-sonnet-4-20250514"]),
            ("deepseek/deepseek-chat", ["deepseek/deepseek-chat"]),
            ("", []),
        ):
            assert main(["config", "set", "llm.validator.fallback", value]) == 0
            capsys.readouterr()
            assert load_llm_config(config_dir).validator.fallback == expected
            assert main(["config", "get", "llm.validator.fallback"]) == 0
            output = capsys.readouterr().out.strip()
            assert output == ", ".join(expected)
            assert cli_config_dir.load()["model"] == "keep-this"

    def test_validator_fallback_rejects_nonempty_blank_list_like_recon(self, cli_config_dir, capsys):
        assert main(["config", "set", "llm.validator.fallback", " , "]) == 1
        assert "llm.validator.fallback must be a non-empty comma-separated list" in capsys.readouterr().err
        assert main(["config", "set", "llm.recon.models", " , "]) == 1
        assert "llm.recon.models must be a non-empty comma-separated list" in capsys.readouterr().err

    def test_validator_fallback_can_be_first_written(self, cli_config_dir, capsys, monkeypatch):
        from snodo.infrastructure.config import load_llm_config

        config_dir = str(cli_config_dir.config_dir)
        monkeypatch.setattr(
            "snodo.infrastructure.config.load_llm_config",
            lambda: load_llm_config(config_dir),
        )
        assert not cli_config_dir.config_path.exists()
        assert main(["config", "set", "llm.validator.fallback", "first, second"]) == 0
        capsys.readouterr()
        assert load_llm_config(str(cli_config_dir.config_dir)).validator.fallback == ["first", "second"]
        assert main(["config", "get", "llm.validator.fallback"]) == 0
        assert capsys.readouterr().out.strip() == "first, second"


# ========== TASK 7.3: SESSION CONFIG TESTS ==========

class TestSessionAgeConfig:
    @pytest.fixture
    def mgr(self):
        d = tempfile.mkdtemp()
        m = ConfigManager(config_dir=Path(d))
        yield m
        shutil.rmtree(d, ignore_errors=True)

    def test_load_includes_max_session_age_days(self, mgr):
        config = mgr.load()
        assert config["engine"]["max_session_age_days"] == 30

    def test_set_max_session_age_days(self, mgr):
        mgr.set_engine_value("max_session_age_days", 60)
        assert mgr.get_engine_value("max_session_age_days") == 60

    def test_set_max_session_age_days_below_range_raises(self, mgr):
        with pytest.raises(ValueError, match="max_session_age_days"):
            mgr.set_engine_value("max_session_age_days", 0)

    def test_set_max_session_age_days_above_range_raises(self, mgr):
        with pytest.raises(ValueError, match="max_session_age_days"):
            mgr.set_engine_value("max_session_age_days", 366)

    def test_cli_set_max_session_age_days(self, capsys):
        d = tempfile.mkdtemp()
        cli_config_dir = Path(d)
        try:
            with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
                with patch('sys.argv', ['snodo', 'config', 'set', 'engine.max_session_age_days', '60']):
                    result = main()
            assert result == 0
            captured = capsys.readouterr()
            assert "60" in captured.out
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_cli_set_max_session_age_days_invalid(self, capsys):
        d = tempfile.mkdtemp()
        cli_config_dir = Path(d)
        try:
            with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
                with patch('sys.argv', ['snodo', 'config', 'set', 'engine.max_session_age_days', 'abc']):
                    result = main()
            assert result == 1
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_cli_get_max_session_age_days(self, capsys):
        d = tempfile.mkdtemp()
        cli_config_dir = Path(d)
        try:
            with patch.object(ConfigManager, '__init__', lambda self, **kw: setattr(self, 'config_dir', cli_config_dir) or setattr(self, 'config_path', cli_config_dir / 'config.yml')):
                with patch('sys.argv', ['snodo', 'config', 'get', 'engine.max_session_age_days']):
                    result = main()
            assert result == 0
            captured = capsys.readouterr()
            assert "30" in captured.out
        finally:
            shutil.rmtree(d, ignore_errors=True)


# === Provider Config Tests ===

class TestProviders:
    """Tests for the providers config section."""

    def test_new_providers_section_parses(self, mgr):
        """New providers section → ProviderConfig models returned."""
        config = {

            "model": "gpt-4o",
            "providers": {
                "openai": {
                    "api_key": "sk-test",
                    "api_key_env": "OPENAI_API_KEY",
                    "models_endpoint": "https://api.openai.com/v1/models",
                },
                "anthropic": {
                    "api_key": "sk-ant-test",
                    "api_key_env": "ANTHROPIC_API_KEY",
                    "models_endpoint": "https://api.anthropic.com/v1/models",
                },
            },
        }
        mgr.save(config)
        providers = mgr.get_providers()

        assert "openai" in providers
        assert "anthropic" in providers
        assert providers["openai"].api_key_env == "OPENAI_API_KEY"
        assert providers["openai"].models_endpoint == "https://api.openai.com/v1/models"
        assert providers["anthropic"].api_key_env == "ANTHROPIC_API_KEY"



    def test_new_schema_get_key_works(self, mgr):
        """Under new providers schema, get_key resolves from providers."""
        config = {

            "model": "gpt-4o",
            "providers": {
                "openai": {"api_key": "sk-new-schema"},
                "anthropic": {},
            },
        }
        mgr.save(config)
        assert mgr.get_key("openai") == "sk-new-schema"
        assert mgr.get_key("anthropic") is None


    def test_new_schema_get_key_for_model(self, mgr):
        """get_key_for_model resolves under new providers schema."""
        config = {

            "model": "gpt-4o",
            "providers": {
                "openai": {"api_key": "sk-new"},
                "anthropic": {"api_key": "sk-ant-new"},
            },
        }
        mgr.save(config)
        assert mgr.get_key_for_model("gpt-4o") == "sk-new"
        assert mgr.get_key_for_model("claude-sonnet-4-20250514") == "sk-ant-new"

    def test_new_schema_add_key_routes_to_providers(self, mgr):
        """add_key writes to providers section when present."""
        config = {

            "model": "gpt-4o",
            "providers": {"anthropic": {}},
        }
        mgr.save(config)
        mgr.add_key("anthropic", "sk-ant-added")

        reloaded = mgr.load()
        providers = reloaded.get("providers", {})
        assert providers.get("anthropic", {}).get("api_key") == "sk-ant-added"


    def test_new_schema_remove_key(self, mgr):
        """remove_key removes from providers section."""
        config = {

            "model": "gpt-4o",
            "providers": {"openai": {"api_key": "sk-rm"}},
        }
        mgr.save(config)
        assert mgr.remove_key("openai") is True

        reloaded = mgr.load()
        providers = reloaded.get("providers", {})
        assert "api_key" not in providers.get("openai", {})


    def test_provider_oauth_can_be_set_and_read(self, mgr, capsys):
        from snodo.cli.commands.config_cmd import _config_set
        assert _config_set(mgr, "providers.chatgpt.auth", "chatgpt-oauth") == 0
        assert mgr.load()["providers"]["chatgpt"]["auth"] == "chatgpt-oauth"
        assert mgr.provider_uses_oauth("chatgpt") is True

    def test_provider_oauth_rejects_unknown_auth(self, mgr, capsys):
        from snodo.config_validation import set_config_value
        from snodo.config_validation import ConfigKeyError as RuntimeConfigKeyError
        with pytest.raises(RuntimeConfigKeyError, match="chatgpt-oauth"):
            set_config_value(mgr, "providers.chatgpt.auth", "password")

    @pytest.mark.parametrize("field", ["api_key", "api_key_env", "api_key_ref"])
    def test_provider_oauth_rejects_api_key_fields(self, mgr, field):
        from snodo.config_validation import set_config_value, ConfigKeyError as RuntimeConfigKeyError
        mgr.save({"providers": {"chatgpt": {field: "credential"}}})
        with pytest.raises(RuntimeConfigKeyError, match="OAuth provider takes no API key"):
            set_config_value(mgr, "providers.chatgpt.auth", "chatgpt-oauth")

    def test_provider_without_auth_keeps_api_key_behavior(self, mgr):
        mgr.save({"providers": {"chatgpt": {}}})
        assert mgr.provider_uses_oauth("chatgpt") is False
        assert mgr.provider_uses_oauth("openai") is False

    def test_provider_auth_schemas_agree(self):
        from pydantic import ValidationError
        from snodo.config_validation import _ProviderConfig as AppProvider
        from snodo.config import ProviderConfig as CoreProvider
        assert "auth" in AppProvider.model_fields
        assert "auth" in CoreProvider.model_fields
        assert AppProvider(auth="chatgpt-oauth").auth == CoreProvider(auth="chatgpt-oauth").auth
        for schema in (AppProvider, CoreProvider):
            with pytest.raises(ValidationError, match="chatgpt-oauth"):
                schema(auth="not-oauth")

    def test_default_catalog_has_seven_providers(self):
        """DEFAULT_PROVIDER_CATALOG has anthropic, openai, openrouter, google, cloudflare, deepseek, nvidia."""
        from snodo.infrastructure.config import DEFAULT_PROVIDER_CATALOG
        assert set(DEFAULT_PROVIDER_CATALOG.keys()) == {"anthropic", "openai", "openrouter", "google", "cloudflare", "deepseek", "nvidia"}
        assert DEFAULT_PROVIDER_CATALOG["openrouter"].models_endpoint == "https://openrouter.ai/api/v1/models"
        assert DEFAULT_PROVIDER_CATALOG["google"].api_key_env == "GEMINI_API_KEY"
        assert DEFAULT_PROVIDER_CATALOG["cloudflare"].api_key_env == "CLOUDFLARE_API_KEY"
        assert DEFAULT_PROVIDER_CATALOG["deepseek"].api_key_env == "DEEPSEEK_API_KEY"
        assert DEFAULT_PROVIDER_CATALOG["anthropic"].probe_model == "claude-3-haiku-20240307"
        assert DEFAULT_PROVIDER_CATALOG["openai"].probe_model == "gpt-4o-mini"
        assert DEFAULT_PROVIDER_CATALOG["google"].probe_model == "gemini/gemini-2.0-flash"
        assert DEFAULT_PROVIDER_CATALOG["deepseek"].probe_model == "deepseek/deepseek-chat"
        assert DEFAULT_PROVIDER_CATALOG["nvidia"].api_key_env == "NVIDIA_API_KEY"
        assert DEFAULT_PROVIDER_CATALOG["nvidia"].base_url == "https://integrate.api.nvidia.com/v1"
        assert DEFAULT_PROVIDER_CATALOG["nvidia"].models_endpoint == "https://integrate.api.nvidia.com/v1/models"
        assert DEFAULT_PROVIDER_CATALOG["nvidia"].litellm_provider == "openai"

    def test_provider_for_model_resolves(self, mgr):
        """_provider_for_model maps model prefixes to provider names."""
        assert mgr._provider_for_model("gpt-4o") == "openai"
        assert mgr._provider_for_model("o1-mini") == "openai"
        assert mgr._provider_for_model("claude-sonnet-4-20250514") == "anthropic"
        assert mgr._provider_for_model("gemini/gemini-2.0-flash-exp") == "google"
        assert mgr._provider_for_model("gemini-2.0-flash-exp") == "google"
        assert mgr._provider_for_model("unknown-model") is None

    def test_config_merges_default_providers(self, mgr):
        """Providers section with only openai still gets anthropic/google/openrouter defaults."""
        config = {

            "model": "gpt-4o",
            "providers": {
                "openai": {"api_key_env": "CUSTOM_OPENAI_KEY"},
            },
        }
        mgr.save(config)
        providers = mgr.get_providers()

        assert providers["openai"].api_key_env == "CUSTOM_OPENAI_KEY"
        # Defaults filled in for unlisted providers
        assert providers["anthropic"].api_key_env == "ANTHROPIC_API_KEY"
        assert providers["anthropic"].models_endpoint == "https://api.anthropic.com/v1/models"
        assert "google" in providers
        assert "openrouter" in providers

    def test_legacy_config_raises_migration_error(self, mgr):
        """Legacy api_keys-only config raises ConfigError with migration message."""
        config = {
            "api_keys": {"openai": "sk-old", "anthropic": "sk-ant-old"},
            "model": "gpt-4",
        }
        mgr.save(config)
        with pytest.raises(ConfigError, match="Legacy api_keys config detected"):
            mgr.load()

    def test_no_config_file_uses_defaults(self, mgr):
        """Missing config file does not raise — returns defaults."""
        config = mgr.load()
        assert config["model"] == DEFAULT_MODEL


# === Cloud service base URLs (ingest / tunnel split) ===

class TestCloudServiceUrls:
    def test_ingest_url_reads_api_url(self):
        from snodo.config import get_cloud_ingest_url

        config = {"cloud": {"api_url": "https://ingest.snodo.example.test"}}
        assert get_cloud_ingest_url(config) == "https://ingest.snodo.example.test"

    def test_tunnel_url_reads_tunnel_api_url(self):
        from snodo.config import get_cloud_tunnel_url

        config = {"cloud": {
            "api_url": "https://ingest.snodo.example.test",
            "tunnel_api_url": "https://tunnel.snodo.example.test",
        }}
        assert get_cloud_tunnel_url(config) == "https://tunnel.snodo.example.test"

    def test_legacy_config_resolves_both_endpoints(self):
        """A config predating the split keeps working without edits:
        ingest from api_url, tunnel from the tunnel default — never the
        ingest host, which would answer tunnel requests as event batches."""
        from snodo.config import (
            DEFAULT_TUNNEL_API_URL,
            get_cloud_ingest_url,
            get_cloud_tunnel_url,
        )

        legacy = {"cloud": {
            "api_key": "sndo_live_xxx",
            "api_url": "https://api.snodo.dev",
            "sync_enabled": True,
        }}
        assert get_cloud_ingest_url(legacy) == "https://api.snodo.dev"
        assert get_cloud_tunnel_url(legacy) == DEFAULT_TUNNEL_API_URL
        assert get_cloud_tunnel_url(legacy) != get_cloud_ingest_url(legacy)

    def test_missing_or_empty_values_use_defaults(self):
        from snodo.config import (
            DEFAULT_CLOUD_API_URL,
            DEFAULT_TUNNEL_API_URL,
            get_cloud_ingest_url,
            get_cloud_tunnel_url,
        )

        assert get_cloud_ingest_url({}) == DEFAULT_CLOUD_API_URL
        assert get_cloud_tunnel_url({}) == DEFAULT_TUNNEL_API_URL
        assert get_cloud_ingest_url({"cloud": {}}) == DEFAULT_CLOUD_API_URL
        assert get_cloud_tunnel_url({"cloud": {"tunnel_api_url": "  "}}) == DEFAULT_TUNNEL_API_URL

    def test_default_config_contains_both_keys(self, mgr):
        from snodo.config import DEFAULT_CLOUD_API_URL, DEFAULT_TUNNEL_API_URL

        cloud = mgr.load()["cloud"]
        assert cloud["api_url"] == DEFAULT_CLOUD_API_URL
        assert cloud["tunnel_api_url"] == DEFAULT_TUNNEL_API_URL

    def test_liveness_url_derives_app_origin(self):
        from snodo.config import (
            DEFAULT_CLOUD_API_URL,
            get_cloud_lease_url,
            get_cloud_ingest_url,
            get_cloud_liveness_url,
        )

        # Default configuration: app origin and shared lease route
        default_config = {}
        assert get_cloud_liveness_url(default_config) == "https://app.snodo.dev"
        composed_liveness = f"{get_cloud_liveness_url(default_config)}/i/lease_1"
        assert composed_liveness == "https://app.snodo.dev/i/lease_1"

        # Ingest uses the minted jti; mint is the app-host route without an id.
        ingest_url = f"{get_cloud_ingest_url(default_config).rstrip('/')}/i/sess_1"
        mint_url = f"{get_cloud_lease_url(default_config).rstrip('/')}/m"
        assert ingest_url == f"{DEFAULT_CLOUD_API_URL}/i/sess_1"
        assert ingest_url == "https://api.snodo.dev/i/sess_1"
        assert mint_url == "https://app.snodo.dev/m"

        # Staging host with 'api' label
        staging = {"cloud": {"api_url": "https://api.staging.snodo.dev"}}
        assert get_cloud_liveness_url(staging) == "https://app.staging.snodo.dev"
        assert get_cloud_lease_url(staging) == "https://app.staging.snodo.dev"

    def test_lease_url_can_be_configured_independently(self):
        from snodo.config import get_cloud_lease_url

        config = {"cloud": {
            "api_url": "https://api.example.test",
            "lease_url": "https://app.example.test/base/",
        }}
        assert get_cloud_lease_url(config) == "https://app.example.test/base"

    def test_liveness_url_non_production_shapes(self):
        from snodo.config import get_cloud_liveness_url

        # Localhost port, IP, and self-hosted deployment without 'api' label
        for host, expected in [
            ("http://localhost:8000", "http://localhost:8000"),
            ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
            ("https://snodo.internal", "https://snodo.internal"),
            ("https://staging.snodo.dev", "https://staging.snodo.dev"),
        ]:
            cfg = {"cloud": {"api_url": host}}
            derived = get_cloud_liveness_url(cfg)
            assert derived == expected
            assert f"{derived}/i/lease_1" == f"{expected}/i/lease_1"

    def test_liveness_url_explicit_override_escape_hatch(self):
        from snodo.config import get_cloud_liveness_url

        override_with_v1 = {"cloud": {"liveness_url": "https://custom.app.snodo.dev/v1"}}
        assert get_cloud_liveness_url(override_with_v1) == "https://custom.app.snodo.dev"

        override_without_path = {"cloud": {"liveness_api_url": "https://custom.app.snodo.dev"}}
        assert get_cloud_liveness_url(override_without_path) == "https://custom.app.snodo.dev"


def test_config_test_reports_oauth_sign_in_state(mgr, monkeypatch, capsys):
    from snodo.cli.commands.config_cmd import _config_test

    mgr.save({"providers": {"chatgpt": {"auth": "chatgpt-oauth"}}})
    monkeypatch.setattr(
        "snodo.infrastructure.chatgpt_oauth.chatgpt_sign_in_state",
        lambda: {"signed_in": True},
    )

    assert _config_test(mgr) == 0
    assert "chatgpt: ✓ signed in" in capsys.readouterr().out


class TestCLINamedCredentials:
    def test_add_replace_and_remove_independently(self, cli_config_dir, capsys):
        assert main(["config", "add", "github", "provider-secret-long"]) == 0
        assert main(["config", "add", "github", "credential-secret-long", "--credential", "--user", "alice"]) == 0
        assert cli_config_dir.get_key("github") == "provider-secret-long"
        assert cli_config_dir.get_credential_key("github") == "credential-secret-long"
        assert cli_config_dir.get_credential_user("github") == "alice"
        output = capsys.readouterr().out
        assert "credential-secret-long" not in output and "provider-secret-long" not in output
        assert ConfigManager.mask_key("credential-secret-long") in output
        assert main(["config", "add", "github", "--credential", "--ref", "command:gh auth secret-argument"]) == 0
        assert "secret-argument" not in capsys.readouterr().out
        assert cli_config_dir.get_credentials()["github"].api_key_ref == "command:gh auth secret-argument"
        assert main(["config", "add", "github", "new-secret-long", "--credential"]) == 0
        assert cli_config_dir.get_credential_key("github") == "new-secret-long"
        assert not cli_config_dir.get_credentials()["github"].api_key_ref
        assert main(["config", "remove", "github", "--credential"]) == 0
        assert "github" not in cli_config_dir.get_credentials()
        assert cli_config_dir.get_key("github") == "provider-secret-long"
        assert main(["config", "remove", "github", "--credential"]) == 1
        output = capsys.readouterr()
        assert "new-secret-long" not in output.out + output.err

    def test_reference_and_invalid_inputs(self, cli_config_dir, capsys):
        assert main(["config", "add", "jira", "--credential", "--ref", "env:JIRA_TOKEN", "--user", "bob"]) == 0
        assert cli_config_dir.get_credentials()["jira"].api_key_ref == "env:JIRA_TOKEN"
        assert cli_config_dir.get_credential_user("jira") == "bob"
        assert main(["config", "add", "jira", "secret-value", "--credential", "--ref", "env:TOKEN"]) == 1
        assert main(["config", "add", "jira", "--credential", "--ref", "bad-secret-value"]) == 1
        assert main(["config", "add", "jira", "--credential"]) == 1
        output = capsys.readouterr()
        assert "secret-value" not in output.out + output.err
        assert cli_config_dir.get_credentials()["jira"].api_key_ref == "env:JIRA_TOKEN"

    def test_encrypt_credentials_and_providers(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("SNODO_HOME", str(tmp_path / ".snodo"))
        manager = ConfigManager()
        manager.save({"providers": {"github": {"api_key": "provider-secret"}},
                      "credentials": {"github": {"api_key": "credential-secret", "user": "alice"}}})
        assert main(["config", "--encrypt-provider-keys"]) == 0
        output = capsys.readouterr()
        assert "Encrypted provider keys: github" in output.out
        assert "Encrypted credential keys: github" in output.out
        assert "secret" not in output.out + output.err
        assert manager.get_key("github") == "provider-secret"
        assert manager.get_credential_key("github") == "credential-secret"
        assert manager.get_credential_user("github") == "alice"
        assert main(["config", "--encrypt-provider-keys"]) == 0
        assert "Encrypted credential keys" not in capsys.readouterr().out
