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
