"""Read-only validation of the user configuration file."""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, ValidationError, model_validator

from snodo.compiler.models import ModelSelectionConfig
from snodo.config import ConfigManager, ProviderConfig
from snodo.infrastructure.config import LlmConfig


class _EngineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_subtask_depth: int = Field(default=3, ge=1, le=10)
    max_session_age_days: int = Field(default=30, ge=1, le=365)
    token_ttl_seconds: int = Field(default=600, ge=60, le=86400)


class _CloudConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    api_key: str = ""
    base_url: str = ""
    api_url: str = "https://api.snodo.dev"
    models_url: str = "https://models.snodo.dev/v1"
    tunnel_api_url: str = "https://app.snodo.dev"
    config_api_url: str = "https://app.snodo.dev/v1/config"
    sync_enabled: StrictBool = False
    liveness_interval_seconds: int = Field(default=60, ge=1)
    liveness_url: str | None = None
    liveness_api_url: str | None = None
    lease_url: str | None = None
    lease_api_url: str | None = None
    oauth_metadata_url: str | None = None


class _McpConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    port: int = Field(default=55441, ge=1, le=65535)


class _OpenCodeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_token_warning: int = 150000
    session_reset_on_model_change: bool = False


class _NotificationsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    targets: list[dict[str, Any]] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    silence_threshold_seconds: int = Field(default=900, ge=1)
    delivery_strategy: Literal["all", "first", "backoff", "none"] = "all"


class _ProviderConfig(ProviderConfig):
    model_config = ConfigDict(extra="forbid")
    auth: StrictStr = ""

    @model_validator(mode="after")
    def validate_auth(self):
        if self.auth and self.auth != "chatgpt-oauth":
            raise ValueError("auth must be one of: chatgpt-oauth")
        if self.auth and any((self.api_key, self.api_key_env, self.api_key_ref)):
            raise ValueError("An OAuth provider takes no API key (api_key, api_key_env, or api_key_ref).")
        return self


class _CredentialConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: StrictStr = ""
    api_key: StrictStr = ""
    api_key_env: StrictStr = ""
    api_key_ref: StrictStr = ""


class _UserConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str | None = None
    default_model: str | None = None
    integrations_file: StrictStr | None = None
    providers: dict[str, _ProviderConfig] = Field(default_factory=dict)
    credentials: dict[str, _CredentialConfig] = Field(default_factory=dict)
    engine: _EngineConfig = Field(default_factory=_EngineConfig)
    cloud: _CloudConfig = Field(default_factory=_CloudConfig)
    mcp: _McpConfig = Field(default_factory=_McpConfig)
    opencode: _OpenCodeConfig = Field(default_factory=_OpenCodeConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    notifications: _NotificationsConfig = Field(default_factory=_NotificationsConfig)
    model_selection: ModelSelectionConfig | None = None


_SECRET_PARTS = ("api_key", "token", "secret", "password", "credential")


class ConfigKeyError(ValueError):
    """A dotted config path is unknown or has an invalid value."""


_EDITABLE_SECTIONS = {"providers", "credentials", "cloud", "notifications", "model_selection"}


def is_secret_config_key(key_path: str) -> bool:
    parts = key_path.split(".")
    if len(parts) == 3 and parts[0] == "credentials":
        return parts[2] in {"api_key", "api_key_env", "api_key_ref"}
    return any(part.lower().replace("-", "_").endswith(_SECRET_PARTS) for part in parts) or any(
        part in {"api_key_env", "api_key_ref"} for part in parts
    ) or (parts[0] == "notifications" and "targets" in parts and parts[-1] == "url")


def get_config_value(manager: ConfigManager, key_path: str) -> Any:
    parts = _config_parts(key_path)
    data = _validated_user_config(manager.load())
    if parts[0] == "model_selection":
        if len(parts) != 2 or parts[1] not in ModelSelectionConfig.model_fields:
            raise ConfigKeyError(f"Unknown config key: {key_path}")
        selection = data.get("model_selection")
        if selection is None:
            field = ModelSelectionConfig.model_fields[parts[1]]
            if field.is_required():
                raise ConfigKeyError(f"Not set: {key_path}")
            return field.get_default(call_default_factory=True)
        return selection[parts[1]]
    current: Any = data
    try:
        for part in parts:
            current = current[int(part)] if isinstance(current, list) else current[part]
    except (KeyError, IndexError, ValueError, TypeError):
        raise ConfigKeyError(f"Unknown config key: {key_path}") from None
    if isinstance(current, dict):
        raise ConfigKeyError(f"Config key must name a value: {key_path}")
    return current


def set_config_value(manager: ConfigManager, key_path: str, value: Any) -> None:
    parts = _config_parts(key_path)
    raw = manager.load()
    # Name an existing problem in the file before blaming the key being set.
    base = _validated_user_config(raw)
    if parts[0] == "model_selection":
        if len(parts) != 2 or parts[1] not in ModelSelectionConfig.model_fields:
            raise ConfigKeyError(f"Unknown config key: {key_path}")
        candidate = dict(raw)
        section = raw.get("model_selection")
        if section is None:
            candidate["model_selection"] = {parts[1]: value}
        elif not isinstance(section, dict):
            raise ConfigKeyError("Invalid config value at model_selection")
        else:
            candidate["model_selection"] = {**section, parts[1]: value}
        _validate_candidate_config(candidate, key_path)
        manager.set_value(parts, value)
        return
    # Dynamic entries can be introduced one declared field at a time.
    if parts[0] in {"providers", "credentials"} and len(parts) == 3:
        fields = (_ProviderConfig if parts[0] == "providers" else _CredentialConfig).model_fields
        if parts[2] not in fields:
            raise ConfigKeyError(f"Unknown config key: {key_path}")
        section = raw.setdefault(parts[0], {})
        if not isinstance(section, dict) or not isinstance(section.setdefault(parts[1], {}), dict):
            raise ConfigKeyError(f"Invalid config value at {parts[0]}.{parts[1]}")
        section[parts[1]][parts[2]] = value
        _validate_candidate_config(raw, key_path)
        manager.set_value(parts, value)
        return
    try:
        cursor: Any = base
        for part in parts[:-1]:
            cursor = cursor[int(part)] if isinstance(cursor, list) else cursor[part]
        if isinstance(cursor, list):
            cursor[int(parts[-1])] = value
        elif parts[-1] in cursor:
            cursor[parts[-1]] = value
        else:
            raise KeyError(parts[-1])
    except KeyError as exc:
        raise ConfigKeyError(f"Unknown config key: {key_path}") from exc
    except (IndexError, ValueError, TypeError) as exc:
        raise ConfigKeyError(f"Invalid config value for {key_path}: {exc}") from exc
    _validate_candidate_config(base, key_path)
    manager.set_value(parts, value)


def _config_parts(key_path: str) -> tuple[str, ...]:
    parts = tuple(key_path.split("."))
    if len(parts) < 2 or parts[0] not in _EDITABLE_SECTIONS or any(not p for p in parts):
        raise ConfigKeyError(f"Unknown config key: {key_path}")
    return parts


_SAFE_AUTH_MESSAGES = (
    "auth must be one of: chatgpt-oauth",
    "An OAuth provider takes no API key (api_key, api_key_env, or api_key_ref).",
)


def _specific_validation_message(exc: ValidationError) -> str | None:
    messages = {error.get("msg", "") for error in exc.errors(include_input=False)}
    return next((safe for safe in _SAFE_AUTH_MESSAGES if f"Value error, {safe}" in messages), None)


def _validation_findings(exc: ValidationError) -> list[dict[str, str]]:
    findings = []
    for error in exc.errors(include_input=False, include_url=False):
        loc = tuple(error.get("loc", ()))
        key_path = ".".join(str(part) for part in loc) or "$"
        section = str(loc[0]) if loc else "root"
        kind = error.get("type", "")
        if kind == "extra_forbidden":
            message = "Unknown configuration key."
            hint = f"Check the spelling and supported keys in the {section} section."
        elif loc == ("integrations_file",):
            message = "integrations_file must be a path string."
            hint = "Set integrations_file to a single file path string."
        elif loc == ("llm", "validator", "timeout_seconds"):
            message = "llm.validator.timeout_seconds must be a positive number of seconds."
            hint = "Set llm.validator.timeout_seconds to a number greater than 0."
        else:
            message = "Invalid value or type."
            hint = "Check the expected type and constraints for this setting."
        # Error text is deliberately not included: pydantic messages can
        # include field values, and credential-like keys must never leak.
        if any(str(part).lower().replace("-", "_").endswith(_SECRET_PARTS) for part in loc):
            message = "Invalid secret configuration value."
        findings.append({"path": key_path, "section": section, "message": message, "hint": hint})
    return sorted(findings, key=lambda item: (item["path"], item["message"]))


def _invalid_config_message(findings: list[dict[str, str]]) -> str:
    details = ", ".join(f"{item['path']} ({item['message']})" for item in findings)
    return f"Config file is already invalid: {details}. Run `snodo config validate` to see all findings."


def _validated_user_config(raw: dict) -> dict:
    try:
        return _UserConfig.model_validate(raw).model_dump(mode="python")
    except ValidationError as exc:
        specific = _specific_validation_message(exc)
        if specific is not None:
            raise ConfigKeyError(specific) from exc
        raise ConfigKeyError(_invalid_config_message(_validation_findings(exc))) from exc


def _validate_candidate_config(raw: dict, key_path: str) -> None:
    try:
        _UserConfig.model_validate(raw).model_dump(mode="python")
    except ValidationError as exc:
        specific = _specific_validation_message(exc)
        if specific is not None:
            raise ConfigKeyError(f"Invalid config value for {key_path}: {specific}") from exc
        findings = _validation_findings(exc)
        if key_path.startswith("model_selection.") and findings:
            details = "; ".join(
                item["message"] if item["path"] == key_path else f"{item['path']} ({item['message']})"
                for item in findings
            )
            raise ConfigKeyError(f"Invalid config value for {key_path}: {details}") from exc
        message = findings[0]["message"] if findings else "Invalid config value."
        raise ConfigKeyError(f"Invalid config value for {key_path}: {message}") from exc


def _findings_for_text(text: str, invalid_yaml_path: str) -> list[dict[str, str]]:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError:
        # YAML parser messages can include source snippets; never echo them.
        return [{"path": invalid_yaml_path, "section": "file", "message": "Invalid YAML.", "hint": "Correct the YAML syntax."}]
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return [{"path": "$", "section": "root", "message": "Expected a mapping.", "hint": "Use top-level key/value sections."}]
    try:
        _UserConfig.model_validate(raw)
        return []
    except ValidationError as exc:
        return _validation_findings(exc)


def validate_config_text(text: str) -> list[dict[str, str]]:
    """Validate raw user YAML text and return safe, path-aware findings."""
    return _findings_for_text(text, "$")


def validate_config(manager: ConfigManager) -> list[dict[str, str]]:
    """Validate raw user YAML and return safe, path-aware findings."""
    path: Path = manager.config_path
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return [{"path": str(path), "section": "file", "message": "Invalid YAML.", "hint": "Correct the YAML syntax."}]
    return _findings_for_text(text, str(path))
