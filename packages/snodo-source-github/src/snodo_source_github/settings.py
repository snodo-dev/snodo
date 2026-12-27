"""Parsing and validation for GitHub issues intent source settings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlsplit

from snodo.config import ConfigError, ConfigManager
from snodo.intent_sources import IntentSourceError


ALLOWED_SETTINGS = frozenset({
    "repository", "labels", "api_url", "credentials", "token",
})
DEFAULT_API_URL = "https://api.github.com"
DEFAULT_REFERENCE = "env:GITHUB_TOKEN"


@dataclass(frozen=True)
class GithubSourceSettings:
    """Validated source configuration; credentials remain references until use."""

    repository: str
    labels: tuple[str, ...] = ()
    api_url: str = DEFAULT_API_URL
    credential_ref: str | None = DEFAULT_REFERENCE
    credential_name: str | None = None
    default_token_reference: bool = field(default=True, repr=False)

    def resolve_token(self) -> str | None:
        """Resolve the token for an actual source operation; never retain values."""
        if self.credential_ref is not None:
            if self.default_token_reference:
                try:
                    return ConfigManager._resolve_key_reference(self.credential_ref)
                except ConfigError:
                    return None
            return _resolve(self.credential_ref, "token")
        if self.credential_name:
            manager = ConfigManager()
            try:
                if self.credential_name not in manager.get_credentials():
                    raise IntentSourceError(f"Unknown credential '{self.credential_name}'")
                token = manager.get_credential_key(self.credential_name)
                if not token:
                    raise IntentSourceError(f"Credential '{self.credential_name}' has no key")
            except ConfigError:
                raise IntentSourceError(
                    f"Unable to resolve credential '{self.credential_name}'"
                ) from None
            return token
        return None

    resolve_credentials = resolve_token


def _resolve(reference: str, setting: str) -> str:
    try:
        return ConfigManager._resolve_key_reference(reference)
    except ConfigError:
        raise IntentSourceError(f"Unable to resolve {setting} reference '{reference}'") from None


def parse_settings(settings: Mapping[str, Any]) -> GithubSourceSettings:
    """Parse a GitHub issues source target without resolving any credentials."""
    if not isinstance(settings, Mapping):
        raise IntentSourceError("Invalid setting 'settings': expected a mapping")

    for key in settings:
        if key not in ALLOWED_SETTINGS:
            raise IntentSourceError(f"Invalid setting '{key}': unknown setting")

    repository = settings.get("repository")
    if (
        not isinstance(repository, str)
        or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repository)
        or any(part in {".", ".."} for part in repository.split("/"))
    ):
        raise IntentSourceError(
            "Invalid setting 'repository': expected 'owner/name' with letters, digits, "
            "dots, hyphens, or underscores"
        )

    raw_labels = settings.get("labels", ())
    if not isinstance(raw_labels, (list, tuple)) or any(
        not isinstance(label, str) or not label.strip() for label in raw_labels
    ):
        raise IntentSourceError("Invalid setting 'labels': expected a list of non-empty strings")
    labels = tuple(raw_labels)

    raw_api_url = settings.get("api_url", DEFAULT_API_URL)
    if not isinstance(raw_api_url, str) or not raw_api_url.strip():
        raise IntentSourceError(
            "Invalid setting 'api_url': expected an HTTPS URL without user information, "
            "query, or fragment"
        )
    api_url = raw_api_url.strip().rstrip("/")
    try:
        parts = urlsplit(api_url)
        valid_api_url = (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
            and "?" not in api_url
            and "#" not in api_url
        )
    except ValueError:
        valid_api_url = False
    if not valid_api_url:
        raise IntentSourceError(
            "Invalid setting 'api_url': expected an HTTPS URL without user information, "
            "query, or fragment"
        )

    credential_name = settings.get("credentials")
    if "credentials" in settings and (
        not isinstance(credential_name, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", credential_name)
    ):
        raise IntentSourceError("Invalid setting 'credentials': expected a safe credential name")

    token_supplied = "token" in settings
    token = settings.get("token", None if credential_name else DEFAULT_REFERENCE)
    if token_supplied or token is not None:
        if not isinstance(token, str) or not token.startswith(("env:", "command:")):
            raise IntentSourceError(
                "Invalid setting 'token': use an env:NAME or command:COMMAND reference"
            )
        try:
            ConfigManager._parse_key_reference(token)
        except ConfigError:
            raise IntentSourceError(
                "Invalid setting 'token': expected env:NAME or command:COMMAND"
            ) from None

    return GithubSourceSettings(
        repository=repository,
        labels=labels,
        api_url=api_url,
        credential_ref=token,
        credential_name=credential_name,
        default_token_reference=not token_supplied and credential_name is None,
    )


load_settings = parse_settings
