from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages/snodo-core/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tools/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tracker-linear/src"))

from snodo.trackers.base import TrackerError  # noqa: E402
from snodo_tracker_linear.settings import load_settings, parse_settings  # noqa: E402

BASE = {"team_key": "ENG"}


def test_defaults_and_extra_keys_ignored():
    settings = parse_settings({**BASE, "tracker": "linear", "tracker_identity": "primary"})
    assert settings.team_key == "ENG"
    assert settings.auth == "api_key"
    assert dict(settings.status_mapping) == {
        "pending": "Todo", "in_progress": "In Progress", "completed": "Done",
    }
    assert dict(settings.title_formats) == {"plan": "{title}", "wave": "{title}", "task": "{title}"}
    assert settings.credential_ref == "env:LINEAR_API_KEY"
    assert settings.credential_name is None
    assert load_settings is parse_settings


def test_auth_values():
    assert parse_settings({**BASE, "auth": "api_key"}).auth == "api_key"
    assert parse_settings({**BASE, "auth": "oauth"}).auth == "oauth"


@pytest.mark.parametrize("mapping", [{}, {"completed": "Closed"}, {"blocked": "On hold"}])
def test_status_mapping_replaces_default(mapping):
    assert dict(parse_settings({**BASE, "status_mapping": mapping}).status_mapping) == mapping


@pytest.mark.parametrize("team_key", [
    None, "", "eng", "ENG-1", "ENG 1", "eng1", "E_NG", 123, "ΕΝΓ",
])
def test_invalid_team_key_names_setting(team_key):
    settings = {k: v for k, v in BASE.items() if k != "team_key"}
    if team_key is not None:
        settings["team_key"] = team_key
    with pytest.raises(TrackerError, match="team_key"):
        parse_settings(settings)


@pytest.mark.parametrize(("updates", "setting"), [
    ({"auth": "bearer"}, "auth"),
    ({"auth": "API_KEY"}, "auth"),
    ({"auth": None}, "auth"),
    ({"status_mapping": []}, "status_mapping"),
    ({"status_mapping": {"unknown": "Value"}}, "status_mapping"),
    ({"status_mapping": {"done": "Done"}}, "status_mapping"),
    ({"status_mapping": {"pending": ""}}, "status_mapping"),
    ({"title_formats": []}, "title_formats"),
    ({"title_formats": {"task": "{bad}"}}, "title_formats"),
    ({"title_formats": {"task": "{other}"}}, "title_formats"),
    ({"title_formats": {"epic": "{title}"}}, "title_formats"),
    ({"credentials": "bad/name"}, "credentials"),
    ({"token": "secret-token"}, "token"),
    ({"token": "env:"}, "token"),
])
def test_invalid_settings_name_the_setting(updates, setting):
    with pytest.raises(TrackerError, match=setting):
        parse_settings({**BASE, **updates})


@pytest.mark.parametrize("name", ["", " ", "../linear", "linear/name", "-linear", None, 123])
def test_invalid_named_credentials(name):
    with pytest.raises(TrackerError, match="credentials"):
        parse_settings({**BASE, "credentials": name})


def test_resolves_env_and_command_references_late(monkeypatch):
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    settings = parse_settings(BASE)
    assert settings.credential_ref == "env:LINEAR_API_KEY"
    monkeypatch.setenv("LINEAR_API_KEY", "hidden-token")
    assert settings.resolve_credentials() == "hidden-token"
    command_settings = parse_settings({**BASE, "token": "command:printf command-token"})
    assert command_settings.resolve_credentials() == "command-token"


def test_credentials_not_in_repr_or_resolution_errors(monkeypatch):
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    settings = parse_settings(BASE)
    assert "hidden-token" not in repr(settings)
    with pytest.raises(TrackerError) as error:
        settings.resolve_credentials()
    assert "LINEAR_API_KEY" in str(error.value)
    assert "hidden-token" not in str(error.value)
    with pytest.raises(TrackerError) as parse_error:
        parse_settings({**BASE, "token": "literal-secret"})
    assert "literal-secret" not in str(parse_error.value)


@pytest.fixture
def named_credentials(monkeypatch):
    from snodo.config import ConfigManager

    config = {"credentials": {"linear.prod": {"api_key": "named-secret"}}}
    monkeypatch.setattr(ConfigManager, "load", lambda self: config)
    return config


def test_named_credential_is_resolved_late(named_credentials):
    settings = parse_settings({**BASE, "credentials": "linear.prod"})
    named_credentials["credentials"]["linear.prod"]["api_key"] = "later-secret"
    assert settings.credential_ref is None
    assert settings.resolve_credentials() == "later-secret"
    assert "later-secret" not in repr(settings)
    assert "named-secret" not in repr(settings)


def test_explicit_token_overrides_named_credential(named_credentials, monkeypatch):
    monkeypatch.setenv("EXPLICIT_TOKEN", "explicit-secret")
    settings = parse_settings({**BASE, "credentials": "linear.prod", "token": "env:EXPLICIT_TOKEN"})
    assert settings.resolve_credentials() == "explicit-secret"
    missing = parse_settings({**BASE, "credentials": "missing", "token": "env:EXPLICIT_TOKEN"})
    assert missing.resolve_credentials() == "explicit-secret"


def test_named_credential_errors_are_sanitized(named_credentials):
    missing = parse_settings({**BASE, "credentials": "missing"})
    with pytest.raises(TrackerError, match="missing"):
        missing.resolve_credentials()
    named_credentials["credentials"]["linear.prod"] = {"api_key_env": "MISSING_LINEAR_KEY"}
    with pytest.raises(TrackerError, match="linear.prod") as error:
        parse_settings({**BASE, "credentials": "linear.prod"}).resolve_credentials()
    assert "MISSING_LINEAR_KEY" not in str(error.value)
