"""Named integration credentials are isolated from model providers."""

import pytest

from snodo.config import ConfigError, ConfigManager
from snodo import provider_key_files


@pytest.fixture
def manager(tmp_path):
    return ConfigManager(tmp_path)


def test_credentials_are_explicit_and_separate(manager):
    assert manager.get_credentials() == {}
    manager.save({"credentials": {"jira": {"user": "alice", "api_key": "literal"}}})
    assert manager.get_credentials()["jira"].user == "alice"
    assert manager.get_credential_user("jira") == "alice"
    assert manager.get_credential_key("jira") == "literal"
    assert manager.get_credential_user("missing") is None
    assert manager.get_credential_key("missing") is None
    assert "jira" not in manager.get_providers()


def test_key_precedence(manager, monkeypatch):
    monkeypatch.setenv("CRED_ENV", "environment")
    monkeypatch.setenv("CRED_REF", "reference")
    entry = {"api_key": "literal", "api_key_ref": "env:CRED_REF", "api_key_env": "CRED_ENV"}
    manager.save({"credentials": {"jira": entry}})
    assert manager.get_credential_key("jira") == "literal"
    entry.pop("api_key")
    manager.save({"credentials": {"jira": entry}})
    assert manager.get_credential_key("jira") == "reference"
    entry.pop("api_key_ref")
    manager.save({"credentials": {"jira": entry}})
    assert manager.get_credential_key("jira") == "environment"
    monkeypatch.delenv("CRED_ENV")
    assert manager.get_credential_key("jira") is None


def test_command_reference_and_sanitized_failures(manager):
    manager.save({"credentials": {"jira": {"api_key_ref": "command:printf command-key"}}})
    assert manager.get_credential_key("jira") == "command-key"
    manager.save({"credentials": {"jira": {"api_key_ref": "bad:secret-value"}}})
    with pytest.raises(ConfigError, match="jira") as error:
        manager.get_credential_key("jira")
    assert "secret-value" not in str(error.value)


def test_encrypted_reference(manager, monkeypatch, tmp_path):
    monkeypatch.setattr(provider_key_files, "key_directory", lambda: tmp_path / "keys-home")
    provider_key_files.encrypt("credential.jira", "encrypted-secret")
    manager.save({"credentials": {"jira": {"api_key": "@keys/credential.jira.key"}}})
    assert manager.get_credential_key("jira") == "encrypted-secret"
    for reference in ("@keys/jira.key", "@keys/credential.other.key", "@keys/credential.jira.key/../secret"):
        manager.save({"credentials": {"jira": {"api_key": reference}}})
        with pytest.raises(ConfigError, match="jira") as error:
            manager.get_credential_key("jira")
        assert reference not in str(error.value)
    manager.save({"credentials": {"other": {"api_key": "@keys/credential.other.key"}}})
    with pytest.raises(ConfigError, match="other"):
        manager.get_credential_key("other")


@pytest.mark.parametrize("raw", [[], "secret", {42: {}}, {"../bad": {}}, {"jira": "secret"}, {"jira": {"user": ["secret"]}}])
def test_invalid_credentials_are_rejected_without_values(manager, raw):
    manager.save({"credentials": raw})
    with pytest.raises(ConfigError) as error:
        manager.get_credentials()
    assert "secret" not in str(error.value)


def test_write_and_remove_credential_keys(manager, monkeypatch):
    manager.save({"providers": {"jira": {"api_key": "provider-secret"}}})
    manager.add_credential_key("jira", "first-secret")
    manager.add_credential_key("jira", "second-secret")
    manager.set_credential_user("jira", "alice")
    assert manager.get_credential_key("jira") == "second-secret"
    monkeypatch.setenv("JIRA_TOKEN", "env-secret")
    manager.add_credential_key_reference("jira", " env:JIRA_TOKEN ")
    assert manager.get_credential_key("jira") == "env-secret"
    manager.add_credential_key_reference("jira", "command:printf command-secret")
    assert manager.get_credential_key("jira") == "command-secret"
    manager.set_value(("credentials", "jira", "api_key_env"), "JIRA_TOKEN")
    assert manager.remove_credential_key("jira") is True
    assert manager.load()["credentials"]["jira"] == {"user": "alice"}
    assert not manager.remove_credential_key("jira")
    manager.add_credential_key("other", "secret")
    assert manager.remove_credential_key("other")
    assert "other" not in manager.load()["credentials"]
    assert manager.load()["providers"]["jira"]["api_key"] == "provider-secret"


@pytest.mark.parametrize("name", ["", "../secret", "bad name", None])
def test_write_rejects_invalid_names(manager, name):
    for operation in (lambda: manager.add_credential_key(name, "secret"),
                      lambda: manager.add_credential_key_reference(name, "env:SECRET"),
                      lambda: manager.set_credential_user(name, "alice"),
                      lambda: manager.remove_credential_key(name)):
        with pytest.raises(ConfigError) as error:
            operation()
        assert "secret" not in str(error.value)


def test_invalid_reference_does_not_leak_or_replace_key(manager):
    manager.add_credential_key("jira", "literal-secret")
    for reference in ("bad:literal-secret", "env:literal-secret", "command:'literal-secret"):
        with pytest.raises(ConfigError) as error:
            manager.add_credential_key_reference("jira", reference)
        assert "literal-secret" not in str(error.value)
        assert manager.get_credential_key("jira") == "literal-secret"
    with pytest.raises(ConfigError):
        manager.add_credential_key("jira", "")


def test_encrypt_credentials_isolated_and_backed_up(manager, monkeypatch, tmp_path):
    monkeypatch.setattr(provider_key_files, "key_directory", lambda: tmp_path / "key-home")
    provider_key_files.encrypt("jira", "provider-secret")
    provider_path = provider_key_files.provider_file("jira")
    original_provider_file = provider_path.read_bytes()
    manager.save({"providers": {"jira": {"api_key": "provider-secret"}},
                  "credentials": {"jira": {"api_key": "credential-secret", "user": "alice"},
                                  "other": {"api_key_ref": "env:OTHER"}}})
    original = manager.config_path.read_bytes()
    manager.config_path.with_name("config.yml.bak").write_text("existing")
    assert manager.encrypt_credential_keys() == ["jira"]
    backup = manager.config_path.with_name("config.yml.bak.1")
    assert backup.read_bytes() == original
    assert backup.stat().st_mode & 0o777 == 0o600
    assert manager.get_credential_key("jira") == "credential-secret"
    assert manager.load()["credentials"]["jira"]["api_key"] == "@keys/credential.jira.key"
    assert manager.load()["providers"]["jira"]["api_key"] == "provider-secret"
    assert provider_path.read_bytes() == original_provider_file
    assert manager.encrypt_credential_keys() == []


def test_encrypt_refuses_overwrite_before_changes(manager, monkeypatch, tmp_path):
    monkeypatch.setattr(provider_key_files, "key_directory", lambda: tmp_path / "key-home")
    provider_key_files.encrypt("credential.jira", "old-secret")
    manager.save({"credentials": {"other": {"api_key": "other-secret"},
                                  "jira": {"api_key": "new-secret"}}})
    original = manager.config_path.read_bytes()
    with pytest.raises(ConfigError) as error:
        manager.encrypt_credential_keys()
    assert "new-secret" not in str(error.value)
    assert manager.config_path.read_bytes() == original
    assert not provider_key_files.provider_file("credential.other").exists()
    assert not manager.config_path.with_name("config.yml.bak").exists()


def test_encrypt_invalid_name_and_failure_are_sanitized(manager, monkeypatch, tmp_path):
    monkeypatch.setattr(provider_key_files, "key_directory", lambda: tmp_path / "key-home")
    manager.save({"credentials": {"../bad": {"api_key": "secret-value"}}})
    with pytest.raises(ConfigError) as error:
        manager.encrypt_credential_keys()
    assert "secret-value" not in str(error.value)
    manager.save({"credentials": {"jira": {"api_key": "secret-value"}}})
    def fail(*args):
        raise ValueError("secret-value")
    monkeypatch.setattr(provider_key_files, "encrypt", fail)
    with pytest.raises(ConfigError) as error:
        manager.encrypt_credential_keys()
    assert "secret-value" not in str(error.value)
