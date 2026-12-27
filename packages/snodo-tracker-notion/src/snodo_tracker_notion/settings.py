"""Parsing and validation for Notion tracker targets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Any, Mapping

from snodo.config import ConfigError, ConfigManager
from snodo.trackers.base import TrackerError


TASK_STATUSES = frozenset({
    "pending", "in_progress", "completed", "blocked", "errored", "unmerged",
})
DEFAULT_PROPERTIES = {
    "title": "Name",
    "type": "Type",
    "status": "Status",
    "parent": "Parent",
    "reference": "Snodo ref",
    "github": "GitHub",
}


@dataclass(frozen=True)
class NotionSettings:
    """Validated data source configuration; credentials remain references until use."""

    data_source_id: str
    notion_version: str
    properties: Mapping[str, str]
    type_names: Mapping[str, str]
    status_property_type: str
    status_mapping: Mapping[str, str]
    title_formats: Mapping[str, str]
    credential_ref: str | None = "env:NOTION_TOKEN"
    credential_name: str | None = None

    def resolve_credentials(self) -> str:
        """Resolve credentials for an actual tracker operation; never retain values."""
        token = None
        if self.credential_name and self.credential_ref is None:
            manager = ConfigManager()
            try:
                if self.credential_name not in manager.get_credentials():
                    raise TrackerError(f"Unknown credential '{self.credential_name}'")
                token = manager.get_credential_key(self.credential_name)
                if not token:
                    raise TrackerError(f"Credential '{self.credential_name}' has no key")
            except ConfigError:
                raise TrackerError(f"Unable to resolve credential '{self.credential_name}'") from None
        if self.credential_ref is not None:
            token = _resolve(self.credential_ref, "token")
        return token


def _resolve(reference: str, setting: str) -> str:
    try:
        return ConfigManager._resolve_key_reference(reference)
    except ConfigError:
        raise TrackerError(f"Unable to resolve {setting} reference '{reference}'") from None


def parse_settings(settings: Mapping[str, Any]) -> NotionSettings:
    """Parse a Notion integration target without resolving any credentials."""
    if not isinstance(settings, Mapping):
        raise TrackerError("Invalid setting 'settings': expected a mapping")

    raw_id = settings.get("data_source_id")
    if not isinstance(raw_id, str) or not re.fullmatch(
        r"(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})", raw_id
    ):
        raise TrackerError(
            "Invalid setting 'data_source_id': expected 32 hexadecimal digits with or without dashes"
        )
    compact = raw_id.replace("-", "").lower()
    data_source_id = f"{compact[:8]}-{compact[8:12]}-{compact[12:16]}-{compact[16:20]}-{compact[20:]}"

    notion_version = settings.get("notion_version", "2026-03-11")
    if not isinstance(notion_version, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", notion_version):
        raise TrackerError("Invalid setting 'notion_version': expected a YYYY-MM-DD date")
    try:
        date.fromisoformat(notion_version)
    except ValueError:
        raise TrackerError("Invalid setting 'notion_version': expected a YYYY-MM-DD date") from None

    def named_mapping(name: str, default: dict[str, str]) -> dict[str, str]:
        value = settings.get(name, default)
        if not isinstance(value, Mapping) or any(
            not isinstance(k, str) or not isinstance(v, str) or not v.strip()
            for k, v in value.items()
        ):
            raise TrackerError(f"Invalid setting '{name}': expected a mapping of names to strings")
        return dict(value)

    supplied_properties = named_mapping("properties", {})
    if set(supplied_properties) - set(DEFAULT_PROPERTIES):
        raise TrackerError("Invalid setting 'properties': unknown property name")
    properties = {**DEFAULT_PROPERTIES, **supplied_properties}
    type_names = named_mapping("type_names", {"plan": "Plan", "wave": "Wave", "task": "Task"})
    if set(type_names) != {"plan", "wave", "task"}:
        raise TrackerError("Invalid setting 'type_names': expected plan, wave, and task names")
    status_property_type = settings.get("status_property_type", "status")
    if status_property_type not in ("status", "select"):
        raise TrackerError("Invalid setting 'status_property_type': expected 'status' or 'select'")
    status_mapping = named_mapping("status_mapping", {
        "pending": "Not started", "in_progress": "In progress", "completed": "Done",
    })
    if set(status_mapping) - TASK_STATUSES:
        raise TrackerError("Invalid setting 'status_mapping': keys must be Snodo task statuses")
    title_formats = named_mapping("title_formats", {"plan": "{title}", "wave": "{title}", "task": "{title}"})
    if set(title_formats) - {"plan", "wave", "task"} or any(
        re.search(r"{(?!title}|reference})[^{}]*}", v) for v in title_formats.values()
    ):
        raise TrackerError("Invalid setting 'title_formats': templates may use only {title} and {reference}")

    credential_name = settings.get("credentials")
    if "credentials" in settings and (
        not isinstance(credential_name, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", credential_name)
    ):
        raise TrackerError("Invalid setting 'credentials': expected a safe credential name")

    token = settings.get("token", None if credential_name else "env:NOTION_TOKEN")
    if token is not None or "token" in settings:
        if not isinstance(token, str) or not token.startswith(("env:", "command:")):
            raise TrackerError("Invalid setting 'token': use an env:NAME or command:COMMAND reference")
        try:
            ConfigManager._parse_key_reference(token)
        except ConfigError:
            raise TrackerError("Invalid setting 'token': expected env:NAME or command:COMMAND") from None

    return NotionSettings(
        data_source_id, notion_version, MappingProxyType(properties), MappingProxyType(type_names),
        status_property_type, MappingProxyType(status_mapping), MappingProxyType(title_formats),
        token, credential_name,
    )


load_settings = parse_settings
