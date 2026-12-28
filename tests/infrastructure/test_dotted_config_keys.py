"""Typed dotted-path access to provider, cloud, and notification settings."""

import pytest

from snodo.config import ConfigManager
from snodo.config_validation import ConfigKeyError, get_config_value, is_secret_config_key, set_config_value


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("providers.ollama.base_url", "http://localhost:11434/v1"),
        ("providers.ollama.litellm_provider", "openai"),
        ("cloud.sync_enabled", True),
        ("notifications.silence_threshold_seconds", 1200),
        ("notifications.events", ["job_finished"]),
    ],
)
def test_set_get_round_trip(tmp_path, key, value):
    manager = ConfigManager(config_dir=tmp_path)
    set_config_value(manager, key, value)
    assert get_config_value(manager, key) == value


def test_setting_provider_base_url_creates_provider_entry(tmp_path):
    manager = ConfigManager(config_dir=tmp_path)
    set_config_value(manager, "providers.vllm.base_url", "http://localhost:8000/v1")
    assert manager.load()["providers"]["vllm"]["base_url"] == "http://localhost:8000/v1"


def test_unknown_key_is_rejected(tmp_path):
    with pytest.raises(ConfigKeyError, match="Unknown config key: cloud.typo"):
        set_config_value(ConfigManager(config_dir=tmp_path), "cloud.typo", "x")


def test_wrong_type_is_rejected(tmp_path):
    with pytest.raises(ConfigKeyError, match="Invalid config value"):
        set_config_value(ConfigManager(config_dir=tmp_path), "cloud.sync_enabled", "yes")


def test_secret_fields_are_identifiable():
    assert is_secret_config_key("providers.ollama.api_key_env")
    assert is_secret_config_key("cloud.api_key")
    assert is_secret_config_key("notifications.targets.0.url")
    assert not is_secret_config_key("providers.ollama.base_url")


@pytest.fixture(params=["root", "core"])
def validator(request):
    if request.param == "root":
        from snodo import config_validation
        return config_validation

    import importlib.util
    import sys
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "packages/snodo-core/src/snodo/config_validation.py"
    spec = importlib.util.spec_from_file_location("core_config_validation_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_credentials_validation_and_secret_paths(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"credentials": {"service": {
        "user": "alice", "api_key": "key", "api_key_env": "ENV", "api_key_ref": "env:ENV",
    }}})
    assert validator.validate_config(manager) == []
    assert validator.get_config_value(manager, "credentials.service.user") == "alice"
    assert not validator.is_secret_config_key("credentials.service.user")
    assert not validator.is_secret_config_key("credentials.credential.user")
    for field in ("api_key", "api_key_env", "api_key_ref"):
        assert validator.is_secret_config_key(f"credentials.service.{field}")
    manager.save({"credentials": {"service": {"user": 123, "unknown": "value"}}})
    assert {f["path"] for f in validator.validate_config(manager)} == {
        "credentials.service.user", "credentials.service.unknown",
    }


def test_new_credential_round_trip_and_safe_errors(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    validator.set_config_value(manager, "credentials.new.user", "alice")
    validator.set_config_value(manager, "credentials.new.api_key", "sensitive")
    assert validator.get_config_value(manager, "credentials.new.user") == "alice"
    assert validator.get_config_value(manager, "credentials.new.api_key") == "sensitive"
    with pytest.raises(validator.ConfigKeyError):
        validator.set_config_value(manager, "credentials.new.unknown", "x")
    with pytest.raises(validator.ConfigKeyError) as error:
        validator.set_config_value(manager, "credentials.new.api_key", ["do-not-print"])
    assert "do-not-print" not in str(error.value)
    manager.save({"credentials": {"new": {"api_key": ["stored-secret"]}}})
    with pytest.raises(validator.ConfigKeyError) as error:
        validator.get_config_value(manager, "credentials.new.user")
    assert "stored-secret" not in str(error.value)


def test_unknown_section_is_named_on_set_and_get(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"oauth": {"client_id": "example"}})
    before = manager.config_path.read_text(encoding="utf-8")
    calls = [
        lambda: validator.set_config_value(manager, "cloud.api_key", ""),
        lambda: validator.get_config_value(manager, "cloud.api_key"),
    ]
    for call in calls:
        with pytest.raises(validator.ConfigKeyError) as error:
            call()
        message = str(error.value)
        assert "oauth" in message
        assert "snodo config validate" in message
    assert manager.config_path.read_text(encoding="utf-8") == before


def test_wrong_type_still_names_the_key_being_set(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    with pytest.raises(validator.ConfigKeyError) as error:
        validator.set_config_value(manager, "cloud.sync_enabled", "yes")
    assert "cloud.sync_enabled" in str(error.value)


def test_invalid_secret_field_names_path_without_value(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"credentials": {"service": {"api_key": ["stored-secret"]}}})
    calls = [
        lambda: validator.set_config_value(manager, "credentials.service.user", "alice"),
        lambda: validator.get_config_value(manager, "credentials.service.user"),
    ]
    for call in calls:
        with pytest.raises(validator.ConfigKeyError) as error:
            call()
        message = str(error.value)
        assert "credentials.service.api_key" in message
        assert "stored-secret" not in message
        assert "snodo config validate" in message


def test_refused_set_leaves_file_unchanged(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"oauth": {}, "cloud": {"api_key": "original"}})
    before = manager.config_path.read_text(encoding="utf-8")
    with pytest.raises(validator.ConfigKeyError):
        validator.set_config_value(manager, "cloud.api_key", "replacement")
    assert manager.config_path.read_text(encoding="utf-8") == before


def test_config_validation_copies_are_identical():
    from pathlib import Path

    root_dir = Path(__file__).resolve().parents[2]
    root = root_dir / "snodo/config_validation.py"
    core = root_dir / "packages/snodo-core/src/snodo/config_validation.py"
    assert root.read_text(encoding="utf-8") == core.read_text(encoding="utf-8")
