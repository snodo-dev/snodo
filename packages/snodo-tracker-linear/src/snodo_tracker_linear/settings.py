"""Parsing and validation for Linear tracker targets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from snodo.config import ConfigError, ConfigManager
from snodo.trackers.base import TrackerError


TASK_STATUSES = frozenset({
    "pending", "in_progress", "completed", "blocked", "errored", "unmerged",
})


@dataclass(frozen=True)
class LinearSettings:
    """Validated team configuration; credentials remain references until use."""

    team_key: str
    auth: str
    status_mapping: Mapping[str, str]
    title_formats: Mapping[str, str]
    credential_ref: str | None = "env:LINEAR_API_KEY"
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


def parse_settings(settings: Mapping[str, Any]) -> LinearSettings:
    """Parse a Linear integration target without resolving any credentials."""
    if not isinstance(settings, Mapping):
        raise TrackerError("Invalid setting 'settings': expected a mapping")

    team_key = settings.get("team_key")
    if not isinstance(team_key, str) or not re.fullmatch(r"[A-Z0-9]+", team_key):
        raise TrackerError("Invalid setting 'team_key': expected upper-case letters and digits")

    auth = settings.get("auth", "api_key")
    if auth not in ("api_key", "oauth"):
        raise TrackerError("Invalid setting 'auth': expected 'api_key' or 'oauth'")

    def named_mapping(name: str, default: dict[str, str]) -> dict[str, str]:
        value = settings.get(name, default)
        if not isinstance(value, Mapping) or any(
            not isinstance(k, str) or not isinstance(v, str) or not v.strip()
            for k, v in value.items()
        ):
            raise TrackerError(f"Invalid setting '{name}': expected a mapping of names to strings")
        return dict(value)

    status_mapping = named_mapping("status_mapping", {
        "pending": "Todo", "in_progress": "In Progress", "completed": "Done",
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

    token = settings.get("token", None if credential_name else "env:LINEAR_API_KEY")
    if token is not None or "token" in settings:
        if not isinstance(token, str) or not token.startswith(("env:", "command:")):
            raise TrackerError("Invalid setting 'token': use an env:NAME or command:COMMAND reference")
        try:
            ConfigManager._parse_key_reference(token)
        except ConfigError:
            raise TrackerError("Invalid setting 'token': expected env:NAME or command:COMMAND") from None

    return LinearSettings(
        team_key, auth, MappingProxyType(status_mapping), MappingProxyType(title_formats),
        token, credential_name,
    )


load_settings = parse_settings
