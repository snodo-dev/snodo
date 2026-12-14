"""Parsing and validation for Jira tracker targets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from email.utils import parseaddr
from types import MappingProxyType
from typing import Any, Mapping
from urllib.parse import urlsplit

from snodo.config import ConfigError, ConfigManager
from snodo.trackers.base import TrackerError


@dataclass(frozen=True)
class JiraSettings:
    """Validated project configuration; credentials remain references until use."""

    site: str
    project_key: str
    flavor: str
    issue_types: Mapping[str, str]
    status_mapping: Mapping[str, str]
    title_formats: Mapping[str, str]
    labels: tuple[str, ...]
    fields: Mapping[str, Any]
    email_reference: str | None = None
    credential_ref: str | None = "env:JIRA_API_TOKEN"
    email_literal: str | None = None
    credential_name: str | None = None

    def resolve_credentials(self) -> tuple[str | None, str]:
        """Resolve credentials for an actual tracker operation; never retain values."""
        email = self.email_literal
        needs_user = self.flavor == "cloud" and email is None and self.email_reference is None
        needs_key = self.credential_ref is None
        if self.credential_name and (needs_user or needs_key):
            manager = ConfigManager()
            try:
                if self.credential_name not in manager.get_credentials():
                    raise TrackerError(f"Unknown credential '{self.credential_name}'")
                if needs_user:
                    email = manager.get_credential_user(self.credential_name)
                if needs_key:
                    token = manager.get_credential_key(self.credential_name)
                    if not token:
                        raise TrackerError(f"Credential '{self.credential_name}' has no key")
            except ConfigError:
                raise TrackerError(f"Unable to resolve credential '{self.credential_name}'") from None
        if self.flavor == "cloud" and email is None and self.email_reference:
            email = _resolve(self.email_reference, "email")
        if self.credential_ref is not None:
            token = _resolve(self.credential_ref, "token")
        return email, token



def _resolve(reference: str, setting: str) -> str:
    try:
        return ConfigManager._resolve_key_reference(reference)
    except ConfigError:
        raise TrackerError(f"Unable to resolve {setting} reference '{reference}'") from None


def parse_settings(settings: Mapping[str, Any]) -> JiraSettings:
    """Parse a Jira integration target without resolving any credentials."""
    if not isinstance(settings, Mapping):
        raise TrackerError("Invalid setting 'settings': expected a mapping")
    site = settings.get("site")
    if not isinstance(site, str) or not site.strip():
        raise TrackerError("Invalid setting 'site': expected an HTTPS URL")
    site = site.strip().rstrip("/")
    try:
        parts = urlsplit(site)
        valid_site = (parts.scheme == "https" and bool(parts.hostname) and parts.username is None
                      and parts.password is None and not parts.query and not parts.fragment)
    except ValueError:
        valid_site = False
    if not valid_site:
        raise TrackerError("Invalid setting 'site': expected an HTTPS URL without credentials, query, or fragment")

    project_key = settings.get("project_key")
    if not isinstance(project_key, str) or not re.fullmatch(r"[A-Z0-9]+", project_key):
        raise TrackerError("Invalid setting 'project_key': expected upper-case letters and digits")
    flavor = settings.get("flavor")
    if flavor is None:
        flavor = "cloud" if (parts.hostname or "").lower().endswith(".atlassian.net") else "datacenter"
    if flavor not in ("cloud", "datacenter"):
        raise TrackerError("Invalid setting 'flavor': expected 'cloud' or 'datacenter'")

    def named_mapping(name: str, default: dict[str, str]) -> dict[str, str]:
        value = settings.get(name, default)
        if not isinstance(value, Mapping) or any(not isinstance(k, str) or not isinstance(v, str) or not v.strip() for k, v in value.items()):
            raise TrackerError(f"Invalid setting '{name}': expected a mapping of names to strings")
        return dict(value)

    issue_types = named_mapping("issue_types", {"plan": "Epic", "wave": "Task", "task": "Sub-task"})
    if set(issue_types) != {"plan", "wave", "task"}:
        raise TrackerError("Invalid setting 'issue_types': expected plan, wave, and task names")
    status_mapping = named_mapping("status_mapping", {
        "pending": "To Do", "in_progress": "In Progress", "completed": "Done",
    })
    title_formats = named_mapping("title_formats", {"plan": "{title}", "wave": "{title}", "task": "{title}"})
    if set(title_formats) - {"plan", "wave", "task"} or any(re.search(r"{(?!title}|reference})[^{}]*}", v) for v in title_formats.values()):
        raise TrackerError("Invalid setting 'title_formats': templates may use only {title} and {reference}")
    labels = settings.get("labels", ())
    if not isinstance(labels, (list, tuple)) or any(not isinstance(x, str) or not x for x in labels):
        raise TrackerError("Invalid setting 'labels': expected a list of strings")
    fields = settings.get("fields", {})
    if not isinstance(fields, Mapping):
        raise TrackerError("Invalid setting 'fields': expected a mapping")

    credential_name = settings.get("credentials")
    if "credentials" in settings and (not isinstance(credential_name, str) or
                                       not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", credential_name)):
        raise TrackerError("Invalid setting 'credentials': expected a safe credential name")

    email = settings.get("email", None if credential_name else "env:JIRA_EMAIL")
    email_literal = None
    email_reference = None
    if flavor == "cloud" and (email is not None or "email" in settings):
        if not isinstance(email, str) or not email:
            raise TrackerError("Invalid setting 'email': expected an address or credential reference")
        if email.startswith(("env:", "command:")):
            try:
                ConfigManager._parse_key_reference(email)
            except ConfigError:
                raise TrackerError("Invalid setting 'email': expected env:NAME or command:COMMAND") from None
            email_reference = email
        elif parseaddr(email)[1] == email and "@" in email:
            email_literal = email
        else:
            raise TrackerError("Invalid setting 'email': expected an address or credential reference")

    token = settings.get("token", None if credential_name else "env:JIRA_API_TOKEN")
    if token is not None or "token" in settings:
        if not isinstance(token, str) or not token.startswith(("env:", "command:")):
            raise TrackerError("Invalid setting 'token': use an env:NAME or command:COMMAND reference")
        try:
            ConfigManager._parse_key_reference(token)
        except ConfigError:
            raise TrackerError("Invalid setting 'token': expected env:NAME or command:COMMAND") from None

    return JiraSettings(site, project_key, flavor, MappingProxyType(issue_types), MappingProxyType(status_mapping),
                        MappingProxyType(title_formats), tuple(labels), MappingProxyType(dict(fields)),
                        email_reference, token, email_literal, credential_name)


load_settings = parse_settings
