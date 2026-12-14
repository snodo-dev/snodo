from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages/snodo-core/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tools/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tracker-jira/src"))

from snodo.trackers.base import TrackerError  # noqa: E402
from snodo_tracker_jira.settings import parse_settings  # noqa: E402

BASE = {"site": "https://example.atlassian.net/", "project_key": "ABC1"}


def test_defaults_and_inferred_flavors():
    settings = parse_settings(BASE)
    assert settings.site == "https://example.atlassian.net"
    assert settings.flavor == "cloud"
    assert dict(settings.issue_types) == {"plan": "Epic", "wave": "Task", "task": "Sub-task"}
    assert dict(settings.title_formats) == {"plan": "{title}", "wave": "{title}", "task": "{title}"}
    assert dict(settings.status_mapping) == {
        "pending": "To Do", "in_progress": "In Progress", "completed": "Done",
    }
    assert settings.labels == () and settings.fields == {}
    assert parse_settings({**BASE, "site": "https://jira.example.org"}).flavor == "datacenter"


@pytest.mark.parametrize("mapping", [{}, {"completed": "Closed"}])
def test_status_mapping_replaces_default(mapping):
    assert dict(parse_settings({**BASE, "status_mapping": mapping}).status_mapping) == mapping


@pytest.mark.parametrize(("updates", "setting"), [
    ({"site": "http://example.com"}, "site"),
    ({"site": "https://u:p@example.com"}, "site"),
    ({"site": "https://example.com/?token=x"}, "site"),
    ({"project_key": "abc"}, "project_key"),
    ({"flavor": "server"}, "flavor"),
    ({"issue_types": []}, "issue_types"),
    ({"status_mapping": []}, "status_mapping"),
    ({"title_formats": {"task": "{bad}"}}, "title_formats"),
    ({"labels": "oops"}, "labels"),
    ({"fields": []}, "fields"),
    ({"email": "not-an-email"}, "email"),
    ({"token": "secret-token"}, "token"),
])
def test_invalid_settings_name_the_setting(updates, setting):
    with pytest.raises(TrackerError, match=setting):
        parse_settings({**BASE, **updates})


def test_resolves_env_and_command_references_late(monkeypatch):
    monkeypatch.setenv("JIRA_EMAIL", "user@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "hidden-token")
    settings = parse_settings(BASE)
    assert settings.credential_ref == "env:JIRA_API_TOKEN"
    email, token = settings.resolve_credentials()
    assert (email, token) == ("user@example.com", "hidden-token")
    command_settings = parse_settings({**BASE, "token": "command:printf command-token"})
    assert command_settings.resolve_credentials()[1] == "command-token"


def test_credentials_not_in_repr_or_resolution_errors(monkeypatch):
    monkeypatch.delenv("JIRA_API_TOKEN", raising=False)
    settings = parse_settings({**BASE, "email": "user@example.com", "token": "env:JIRA_API_TOKEN"})
    assert "hidden-token" not in repr(settings)
    with pytest.raises(TrackerError) as error:
        settings.resolve_credentials()
    assert "JIRA_API_TOKEN" in str(error.value)
    assert "hidden-token" not in str(error.value)


def test_datacenter_needs_only_token(monkeypatch):
    monkeypatch.setenv("PAT", "personal-token")
    settings = parse_settings({**BASE, "site": "https://jira.example.org", "token": "env:PAT"})
    assert settings.resolve_credentials() == (None, "personal-token")


@pytest.mark.parametrize("name", ["", " ", "../jira", "jira/name", "-jira", None, 123])
def test_invalid_named_credentials(name):
    with pytest.raises(TrackerError, match="credentials"):
        parse_settings({**BASE, "credentials": name})


@pytest.fixture
def named_credentials(monkeypatch):
    from snodo.config import ConfigManager

    config = {"credentials": {"jira.prod": {"api_key": "named-secret", "user": "named@example.com"}}}
    monkeypatch.setattr(ConfigManager, "load", lambda self: config)
    return config


def test_named_credential_is_resolved_late(named_credentials):
    settings = parse_settings({**BASE, "credentials": "jira.prod"})
    named_credentials["credentials"]["jira.prod"]["api_key"] = "later-secret"
    assert settings.resolve_credentials() == ("named@example.com", "later-secret")
    assert "later-secret" not in repr(settings)
    assert "named@example.com" not in repr(settings)


@pytest.mark.parametrize(("overrides", "expected"), [
    ({}, ("named@example.com", "named-secret")),
    ({"token": "env:EXPLICIT_TOKEN"}, ("named@example.com", "explicit-secret")),
    ({"email": "explicit@example.com"}, ("explicit@example.com", "named-secret")),
    ({"email": "env:EXPLICIT_EMAIL"}, ("explicit@example.com", "named-secret")),
    ({"token": "env:EXPLICIT_TOKEN", "email": "env:EXPLICIT_EMAIL"},
     ("explicit@example.com", "explicit-secret")),
])
def test_named_credential_precedence(named_credentials, monkeypatch, overrides, expected):
    monkeypatch.setenv("EXPLICIT_TOKEN", "explicit-secret")
    monkeypatch.setenv("EXPLICIT_EMAIL", "explicit@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "default-secret")
    monkeypatch.setenv("JIRA_EMAIL", "default@example.com")
    assert parse_settings({**BASE, "credentials": "jira.prod", **overrides}).resolve_credentials() == expected


def test_named_datacenter_does_not_need_user(named_credentials):
    del named_credentials["credentials"]["jira.prod"]["user"]
    settings = parse_settings({**BASE, "site": "https://jira.example.org", "credentials": "jira.prod"})
    assert settings.resolve_credentials() == (None, "named-secret")


def test_named_credential_errors_are_sanitized(named_credentials):
    missing = parse_settings({**BASE, "credentials": "missing"})
    with pytest.raises(TrackerError, match="missing"):
        missing.resolve_credentials()
    named_credentials["credentials"]["jira.prod"] = {"user": "private@example.com"}
    with pytest.raises(TrackerError, match="jira.prod.*no key") as error:
        parse_settings({**BASE, "credentials": "jira.prod"}).resolve_credentials()
    assert "private@example.com" not in str(error.value)


def test_explicit_settings_do_not_require_named_credential(named_credentials, monkeypatch):
    monkeypatch.setenv("EXPLICIT_TOKEN", "secret")
    settings = parse_settings({**BASE, "credentials": "missing", "email": "a@example.com", "token": "env:EXPLICIT_TOKEN"})
    assert settings.resolve_credentials() == ("a@example.com", "secret")
