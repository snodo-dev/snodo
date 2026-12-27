from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages/snodo-core/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tools/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-source-github/src"))

from snodo.intent_sources import IntentSourceError  # noqa: E402
from snodo_source_github.settings import load_settings, parse_settings  # noqa: E402

BASE = {"repository": "owner/repo"}


def test_valid_settings_and_defaults():
    settings = parse_settings(BASE)
    assert settings.repository == "owner/repo"
    assert settings.labels == ()
    assert settings.api_url == "https://api.github.com"
    assert settings.credential_ref == "env:GITHUB_TOKEN"
    assert settings.credential_name is None
    assert load_settings is parse_settings


def test_valid_explicit_settings():
    settings = parse_settings({
        **BASE,
        "labels": ["bug", "help wanted"],
        "api_url": "https://github.example.com/api/v3/",
    })
    assert settings.labels == ("bug", "help wanted")
    assert settings.api_url == "https://github.example.com/api/v3"


@pytest.mark.parametrize("repository", [
    "owner/name-1_2.3", "a/b", "org.with.dots/repo_with_under",
    "User-Name/repo.name",
])
def test_valid_repository_forms(repository):
    assert parse_settings({"repository": repository}).repository == repository


@pytest.mark.parametrize(("mapping", "match"), [
    ({"other": "value"}, "other|repository"),
    ({"repository": "owner/repo", "extra": True}, "extra"),
    ({"repository": "owner/repo", "severity": "high"}, "severity"),
])
def test_unknown_keys_are_rejected(mapping, match):
    with pytest.raises(IntentSourceError, match=match):
        parse_settings(mapping)


def test_non_mapping_is_rejected():
    with pytest.raises(IntentSourceError, match="settings"):
        parse_settings([])


@pytest.mark.parametrize("repository", [
    None, "", "owner", "owner/", "/repo", "owner/repo/extra",
    "owner/repo with space", "owner/repo?", "owner/..", "owner/.",
    "owner/repo#fragment", 123,
])
def test_invalid_repository_names_setting(repository):
    settings = {k: v for k, v in BASE.items() if k != "repository"}
    if repository is not None:
        settings["repository"] = repository
    with pytest.raises(IntentSourceError, match="repository"):
        parse_settings(settings)


@pytest.mark.parametrize("labels", [
    "bug", None, 123, ["bug", ""], ["bug", "  "], ["bug", None], [1],
])
def test_invalid_labels_name_setting(labels):
    with pytest.raises(IntentSourceError, match="labels"):
        parse_settings({**BASE, "labels": labels})


@pytest.mark.parametrize("url", [
    None, "", "  ", "http://api.github.com", "https://",
    "https://user@api.github.com", "https://user:pass@api.github.com",
    "https://api.github.com?foo=bar", "https://api.github.com#fragment",
    "https://api.github.com?", "https://api.github.com#", 123,
])
def test_invalid_api_url_names_setting(url):
    with pytest.raises(IntentSourceError, match="api_url"):
        parse_settings({**BASE, "api_url": url})


@pytest.mark.parametrize("name", ["", " ", "../github", "github/name", "-github", None, 123])
def test_invalid_named_credentials(name):
    with pytest.raises(IntentSourceError, match="credentials"):
        parse_settings({**BASE, "credentials": name})


@pytest.mark.parametrize("token", [
    "secret-token", "ghp_literal", "env:", "env:1BAD", "command:", "command:   ",
    None, 123,
])
def test_invalid_tokens_name_setting(token):
    with pytest.raises(IntentSourceError, match="token"):
        parse_settings({**BASE, "token": token})


def test_literal_token_is_rejected_without_echoing_secret():
    with pytest.raises(IntentSourceError) as error:
        parse_settings({**BASE, "token": "literal-secret"})
    assert "token" in str(error.value)
    assert "literal-secret" not in str(error.value)


def test_default_environment_reference_is_resolved_late(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    settings = parse_settings(BASE)
    assert settings.credential_ref == "env:GITHUB_TOKEN"
    monkeypatch.setenv("GITHUB_TOKEN", "hidden-token")
    assert settings.resolve_token() == "hidden-token"
    assert "hidden-token" not in repr(settings)


def test_default_environment_reference_unset_yields_no_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    settings = parse_settings(BASE)
    assert settings.credential_ref == "env:GITHUB_TOKEN"
    assert settings.resolve_token() is None


def test_command_reference_is_resolved_late():
    settings = parse_settings({**BASE, "token": "command:printf command-token"})
    assert settings.resolve_token() == "command-token"


@pytest.fixture
def named_credentials(monkeypatch):
    from snodo.config import ConfigManager

    config = {"credentials": {"github.prod": {"api_key": "named-secret"}}}
    monkeypatch.setattr(ConfigManager, "load", lambda self: config)
    return config


def test_named_credential_is_resolved_late(named_credentials):
    settings = parse_settings({**BASE, "credentials": "github.prod"})
    named_credentials["credentials"]["github.prod"]["api_key"] = "later-secret"
    assert settings.credential_ref is None
    assert settings.credential_name == "github.prod"
    assert settings.resolve_token() == "later-secret"
    assert "later-secret" not in repr(settings)
    assert "named-secret" not in repr(settings)


def test_explicit_token_overrides_named_credential(named_credentials, monkeypatch):
    monkeypatch.setenv("EXPLICIT_TOKEN", "explicit-secret")
    settings = parse_settings({
        **BASE, "credentials": "github.prod", "token": "env:EXPLICIT_TOKEN",
    })
    assert settings.resolve_token() == "explicit-secret"
    missing = parse_settings({
        **BASE, "credentials": "missing", "token": "env:EXPLICIT_TOKEN",
    })
    assert missing.resolve_token() == "explicit-secret"


def test_named_credential_errors_are_sanitized(named_credentials):
    missing = parse_settings({**BASE, "credentials": "missing"})
    with pytest.raises(IntentSourceError, match="missing"):
        missing.resolve_token()
    named_credentials["credentials"]["github.prod"] = {"api_key_env": "MISSING_GITHUB_KEY"}
    with pytest.raises(IntentSourceError, match="github.prod") as error:
        parse_settings({**BASE, "credentials": "github.prod"}).resolve_token()
    assert "MISSING_GITHUB_KEY" not in str(error.value)


def test_unresolvable_explicit_reference_is_an_error(monkeypatch):
    monkeypatch.delenv("MISSING_GITHUB_TOKEN", raising=False)
    settings = parse_settings({**BASE, "token": "env:MISSING_GITHUB_TOKEN"})
    with pytest.raises(IntentSourceError, match="MISSING_GITHUB_TOKEN") as error:
        settings.resolve_token()
    assert "MISSING_GITHUB_TOKEN" in str(error.value)


def test_resolution_error_never_contains_resolved_secret(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "hidden-token")
    settings = parse_settings({**BASE, "token": "env:GITHUB_TOKEN"})
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(IntentSourceError) as error:
        settings.resolve_token()
    assert "hidden-token" not in str(error.value)
