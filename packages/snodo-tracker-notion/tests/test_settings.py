from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages/snodo-core/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tools/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tracker-notion/src"))

from snodo.trackers.base import TrackerError  # noqa: E402
from snodo_tracker_notion.settings import load_settings, parse_settings  # noqa: E402

BASE = {"data_source_id": "0123456789abcdef0123456789abcdef"}
DASHED = "01234567-89ab-cdef-0123-456789abcdef"


def test_defaults_and_extra_keys_ignored():
    settings = parse_settings({**BASE, "tracker": "notion", "tracker_identity": "primary"})
    assert settings.data_source_id == DASHED
    assert settings.notion_version == "2026-03-11"
    assert dict(settings.properties) == {
        "title": "Name", "type": "Type", "status": "Status",
        "parent": "Parent", "reference": "Snodo ref", "github": "GitHub",
    }
    assert dict(settings.type_names) == {"plan": "Plan", "wave": "Wave", "task": "Task"}
    assert settings.status_property_type == "status"
    assert dict(settings.status_mapping) == {
        "pending": "Not started", "in_progress": "In progress", "completed": "Done",
    }
    assert dict(settings.title_formats) == {"plan": "{title}", "wave": "{title}", "task": "{title}"}
    assert settings.credential_ref == "env:NOTION_TOKEN"
    assert settings.credential_name is None
    assert load_settings is parse_settings


def test_data_source_id_normalises_dashes_and_case():
    upper_dashed = "01234567-89AB-CDEF-0123-456789ABCDEF"
    assert parse_settings({**BASE, "data_source_id": upper_dashed}).data_source_id == DASHED
    assert parse_settings({**BASE, "data_source_id": DASHED}).data_source_id == DASHED
    assert parse_settings({**BASE, "data_source_id": BASE["data_source_id"].upper()}).data_source_id == DASHED


def test_partial_properties_merge_with_defaults():
    settings = parse_settings({**BASE, "properties": {"title": "Title"}})
    assert settings.properties["title"] == "Title"
    assert settings.properties["status"] == "Status"


@pytest.mark.parametrize("mapping", [{}, {"completed": "Closed"}])
def test_status_mapping_replaces_default(mapping):
    assert dict(parse_settings({**BASE, "status_mapping": mapping}).status_mapping) == mapping


@pytest.mark.parametrize("identifier", [
    None, "", "not-a-data-source-id", "0123456789abcdef0123456789abcde",
    "0123456789abcdef0123456789abcdef0", "g123456789abcdef0123456789abcdef",
    "01234567-89ab-cdef-0123-456789abcde", "01234567-89ab-cdef-0123-456789abcdef-",
    "01234567-89ab-cdef-0123-456789abcdeff",
])
def test_invalid_data_source_id_names_setting(identifier):
    settings = {k: v for k, v in BASE.items() if k != "data_source_id"}
    if identifier is not None:
        settings["data_source_id"] = identifier
    with pytest.raises(TrackerError, match="data_source_id"):
        parse_settings(settings)


@pytest.mark.parametrize(("updates", "setting"), [
    ({"notion_version": "2026-3-11"}, "notion_version"),
    ({"notion_version": "2026-13-01"}, "notion_version"),
    ({"notion_version": "not-a-date"}, "notion_version"),
    ({"notion_version": 20260311}, "notion_version"),
    ({"properties": []}, "properties"),
    ({"properties": {"unknown": "Column"}}, "properties"),
    ({"properties": {"title": ""}}, "properties"),
    ({"properties": {"title": "   "}}, "properties"),
    ({"type_names": []}, "type_names"),
    ({"type_names": {"plan": "Plan"}}, "type_names"),
    ({"type_names": {"plan": "Plan", "wave": "Wave", "task": "Task", "extra": "X"}}, "type_names"),
    ({"status_property_type": "rich_text"}, "status_property_type"),
    ({"status_property_type": None}, "status_property_type"),
    ({"status_mapping": []}, "status_mapping"),
    ({"status_mapping": {"unknown": "Value"}}, "status_mapping"),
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


@pytest.mark.parametrize("name", ["", " ", "../notion", "notion/name", "-notion", None, 123])
def test_invalid_named_credentials(name):
    with pytest.raises(TrackerError, match="credentials"):
        parse_settings({**BASE, "credentials": name})


def test_resolves_env_and_command_references_late(monkeypatch):
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    settings = parse_settings(BASE)
    assert settings.credential_ref == "env:NOTION_TOKEN"
    monkeypatch.setenv("NOTION_TOKEN", "hidden-token")
    assert settings.resolve_credentials() == "hidden-token"
    command_settings = parse_settings({**BASE, "token": "command:printf command-token"})
    assert command_settings.resolve_credentials() == "command-token"


def test_credentials_not_in_repr_or_resolution_errors(monkeypatch):
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    settings = parse_settings(BASE)
    assert "hidden-token" not in repr(settings)
    with pytest.raises(TrackerError) as error:
        settings.resolve_credentials()
    assert "NOTION_TOKEN" in str(error.value)
    assert "hidden-token" not in str(error.value)
    with pytest.raises(TrackerError) as parse_error:
        parse_settings({**BASE, "token": "literal-secret"})
    assert "literal-secret" not in str(parse_error.value)


@pytest.fixture
def named_credentials(monkeypatch):
    from snodo.config import ConfigManager

    config = {"credentials": {"notion.prod": {"api_key": "named-secret"}}}
    monkeypatch.setattr(ConfigManager, "load", lambda self: config)
    return config


def test_named_credential_is_resolved_late(named_credentials):
    settings = parse_settings({**BASE, "credentials": "notion.prod"})
    named_credentials["credentials"]["notion.prod"]["api_key"] = "later-secret"
    assert settings.credential_ref is None
    assert settings.resolve_credentials() == "later-secret"
    assert "later-secret" not in repr(settings)
    assert "named-secret" not in repr(settings)


def test_explicit_token_overrides_named_credential(named_credentials, monkeypatch):
    monkeypatch.setenv("EXPLICIT_TOKEN", "explicit-secret")
    settings = parse_settings({**BASE, "credentials": "notion.prod", "token": "env:EXPLICIT_TOKEN"})
    assert settings.resolve_credentials() == "explicit-secret"
    missing = parse_settings({**BASE, "credentials": "missing", "token": "env:EXPLICIT_TOKEN"})
    assert missing.resolve_credentials() == "explicit-secret"


def test_named_credential_errors_are_sanitized(named_credentials):
    missing = parse_settings({**BASE, "credentials": "missing"})
    with pytest.raises(TrackerError, match="missing"):
        missing.resolve_credentials()
    named_credentials["credentials"]["notion.prod"] = {"api_key_env": "MISSING_NOTION_KEY"}
    with pytest.raises(TrackerError, match="notion.prod") as error:
        parse_settings({**BASE, "credentials": "notion.prod"}).resolve_credentials()
    assert "MISSING_NOTION_KEY" not in str(error.value)
