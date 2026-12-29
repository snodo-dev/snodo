"""Glue for the getting-started Models step.

This module connects the screens of the getting-started flow to the functions
that already exist for signing in, pulling the cloud's ``starter`` config,
storing an own key, listing a provider's models and checking the configured
models. Every function returns plain data for a screen to show; none prints or
asks a question. A key is never put in a result, and the own-key way never
contacts snodo cloud.
"""

from __future__ import annotations

import io
import re
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from snodo.config import ConfigManager
from snodo.config_pull import (
    build_config,
    changes_to_confirm,
    dropped_names,
    missing_keys,
)
from snodo.config_validation import validate_config_text
from snodo.config_store import read_config_file
from snodo.infrastructure.model_discovery import discover_models
from snodo.paths import resolve_home
from snodo.start.memory import config_fingerprint, load_start, save_start

__all__ = [
    "CheckResult",
    "ConfigChange",
    "ModelChoice",
    "OFFERED_PROVIDERS",
    "OwnKeyResult",
    "PullResult",
    "RoleCheck",
    "SignInResult",
    "check_models",
    "ensure_coder_turn_limit",
    "provider_choices",
    "pull_starter_config",
    "sign_in",
    "use_own_key",
]

#: Provider names offered by name, in alphabetical order. No provider is
#: recommended; any other configured provider is accepted as well.
OFFERED_PROVIDERS = ("anthropic", "deepseek", "google", "openai", "openrouter")
_STARTER_CONFIG = "starter"
_NO_STARTER = (
    "The snodo cloud has no shared config named 'starter' yet; "
    "you can use your own API key instead."
)
_NEEDS_SIGN_IN = (
    "Sign in to snodo cloud first to pull the starter config; "
    "you can use your own API key instead."
)
_CODER_TURN_LIMIT = 30
_TURN_LIMIT_SENTENCE = f"Coder turn limit set to {_CODER_TURN_LIMIT}."
_ROLE_LABELS = {
    "coder": "writes the code",
    "validator": "checks the work",
    "classifier": "sorts the work",
    "recon": "looks around the code",
}


@dataclass(frozen=True)
class SignInResult:
    """Whether the browser sign-in completed."""

    ok: bool
    signed_in: bool
    cancelled: bool
    message: str


@dataclass(frozen=True)
class ConfigChange:
    """One config change safe to show on a screen."""

    path: str
    text: str
    kind: str = ""


@dataclass(frozen=True)
class PullResult:
    """The outcome of pulling the cloud config named ``starter``."""

    ok: bool
    written: bool
    unchanged: bool
    needs_agreement: bool
    no_starter: bool
    needs_sign_in: bool
    message: str
    changes: tuple[ConfigChange, ...] = ()
    dropped: tuple[ConfigChange, ...] = ()
    missing: tuple[str, ...] = ()
    backup: str | None = None
    max_tool_turns_set: bool = False


@dataclass(frozen=True)
class ModelChoice:
    """One model a person can choose for the configured provider."""

    id: str
    model: str
    name: str
    provider: str
    tools: bool
    free: bool = False
    context_window: int = 0


@dataclass(frozen=True)
class OwnKeyResult:
    """The outcome of storing an own key and choosing role models."""

    ok: bool
    provider: str
    key_stored: bool
    models: tuple[ModelChoice, ...]
    coder_model: str | None = None
    validator_model: str | None = None
    classifier_model: str | None = None
    message: str = ""
    max_tool_turns_set: bool = False
    recon_model: str | None = None


@dataclass(frozen=True)
class RoleCheck:
    """One line of the model check for one configured role."""

    role: str
    model: str
    answered: bool | None
    sentence: str
    reason: str = ""
    allowance_used: bool = False
    renews_at: str | None = None


@dataclass(frozen=True)
class CheckResult:
    """The model check result with one line per configured role."""

    ok: bool
    remembered: bool
    roles: tuple[RoleCheck, ...]

    @property
    def lines(self) -> tuple[str, ...]:
        return tuple(item.sentence for item in self.roles)


def _home(home: str | Path | None) -> Path:
    return resolve_home() if home is None else Path(home).expanduser()


def _capture(call: Callable[[], int]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = call()
    return code, out.getvalue(), err.getvalue()


def _redact(text: Any, *secrets: str) -> str:
    """Remove secret-shaped text and any caller-supplied secret."""
    value = str(text or "")
    for secret in secrets:
        if isinstance(secret, str) and secret:
            value = value.replace(secret, "[redacted]")
    try:
        from snodo.mcp.transport import _SECRET_VALUE_RES
    except Exception:
        _SECRET_VALUE_RES = ()
    for pattern in _SECRET_VALUE_RES:
        value = pattern.sub("[redacted]", value)
    return value


def _single_line(text: Any, limit: int = 200) -> str:
    value = " ".join(str(text or "").split())
    if len(value) > limit:
        return value[: limit - 3] + "..."
    return value


def _looks_cancelled(text: str) -> bool:
    lower = text.lower()
    return any(word in lower for word in ("cancel", "denied", "timed out", "timeout"))


_LINE_SECRET_RE = re.compile(
    r"(?i)\b(access[_-]?token|refresh[_-]?token|id[_-]?token|token|"
    r"authorization|api[_-]?key|secret|password|code_verifier)\s*"
    r"([:=])\s*([^\s,;]+)"
)


def _sign_in_line(text: str) -> str:
    """Make one sign-in output line safe to show, with no credential in it."""
    value = _redact(text)
    return _LINE_SECRET_RE.sub(r"\1\2[redacted]", value)


class _LineStream:
    """A text stream that hands complete lines to a callback as they arrive."""

    def __init__(self, on_line: Callable[[str], None]) -> None:
        self._on_line = on_line
        self._buffer = ""

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            text = str(text)
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._emit(line.rstrip("\r"))
        return len(text)

    def flush(self) -> None:
        if self._buffer:
            line, self._buffer = self._buffer, ""
            self._emit(line.rstrip("\r"))

    def finish(self) -> None:
        self.flush()

    def _emit(self, line: str) -> None:
        self._on_line(line)


def sign_in(
    on_line: Callable[[str], None] | None = None,
    *,
    no_browser: bool | None = None,
) -> SignInResult:
    """Start the existing cloud sign-in and report whether it worked.

    When *no_browser* is not given, the side with the pasted code is used if
    no browser can be opened here. Output lines are handed to *on_line* while
    the sign-in waits. Without a callback nothing is printed; the returned
    data never contains a token.
    """
    from snodo.cli.commands.cloud_cmd import (
        NO_BROWSER_NOTICE,
        can_open_browser,
        cloud_login_command,
    )

    effective_no_browser = no_browser
    announce_headless = False
    if effective_no_browser is None:
        if can_open_browser():
            effective_no_browser = False
        else:
            effective_no_browser = True
            announce_headless = True

    lines: list[str] = []

    def emit(raw: str) -> None:
        safe = _sign_in_line(raw)
        lines.append(safe)
        if on_line is not None:
            try:
                on_line(safe)
            except Exception:
                return

    out = _LineStream(emit)
    err = _LineStream(emit)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            if announce_headless:
                print(NO_BROWSER_NOTICE)
            code = cloud_login_command(no_browser=bool(effective_no_browser))
    except KeyboardInterrupt:
        out.finish()
        err.finish()
        return SignInResult(
            False, False, True, "Sign-in was cancelled."
        )
    except Exception as error:
        out.finish()
        err.finish()
        detail = _redact(str(error))
        cancelled = _looks_cancelled(detail)
        return SignInResult(
            False,
            False,
            cancelled,
            "Sign-in was cancelled." if cancelled else "Sign-in did not complete.",
        )
    out.finish()
    err.finish()
    if code == 0:
        return SignInResult(
            True, True, False, "Signed in to snodo cloud."
        )
    combined = "\n".join(lines)
    if _looks_cancelled(combined):
        return SignInResult(False, False, True, "Sign-in was cancelled.")
    return SignInResult(False, False, False, "Sign-in did not complete.")


def provider_choices(home: str | Path | None = None) -> tuple[str, ...]:
    """Return the provider names offered for an own key, alphabetically.

    The five common providers are always offered by name; any provider
    already written in the config is accepted and offered too.
    """
    names = set(OFFERED_PROVIDERS)
    try:
        directory = _home(home)
        raw = ConfigManager(config_dir=directory).load().get("providers", {})
        if isinstance(raw, Mapping):
            for name in raw:
                if isinstance(name, str) and name and name != "snodo-cloud":
                    names.add(name)
    except Exception:
        return tuple(sorted(names))
    return tuple(sorted(names))


def _change_record(item: Mapping[str, Any]) -> ConfigChange:
    return ConfigChange(
        path=str(item.get("path", "")),
        text=str(item.get("text", "")),
        kind=str(item.get("kind", "")),
    )


def _safe_value(value: Any) -> str:
    if value is None:
        return "(not set)"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _single_line(value, 120) if value else "(empty)"
    if isinstance(value, (list, tuple)):
        return ", ".join(_safe_value(item) for item in value)
    if isinstance(value, Mapping):
        return f"<{len(value)} settings>"
    return "<invalid value>"


def _diff_settings(
    new: Any,
    current: Any,
    prefix: str = "",
) -> list[ConfigChange]:
    """List differences outside providers, credentials and notifications."""
    if not isinstance(new, Mapping):
        new = {}
    if not isinstance(current, Mapping):
        current = {}
    changes: list[ConfigChange] = []
    keys = sorted(set(new) | set(current), key=str)
    for key in keys:
        if not prefix and key in ("providers", "credentials", "notifications"):
            continue
        path = f"{prefix}.{key}" if prefix else str(key)
        old_value = current.get(key)
        new_value = new.get(key)
        if old_value == new_value:
            continue
        if isinstance(old_value, Mapping) or isinstance(new_value, Mapping):
            changes.extend(_diff_settings(new_value, old_value, path))
            continue
        if path.lower().endswith(("api_key", "token", "secret", "password")):
            old_text = "***" if old_value else "(not set)"
            new_text = "***" if new_value else "(not set)"
        else:
            old_text = _safe_value(old_value)
            new_text = _safe_value(new_value)
        if old_value is None:
            text = f"{key}: {new_text}"
        elif new_value is None:
            text = f"{key} removed (was {old_text})"
        else:
            text = f"{key} changed from {old_text} to {new_text}"
        changes.append(ConfigChange(path=path, text=text, kind="setting"))
    return changes


def _all_changes(new: Mapping[str, Any], current: Mapping[str, Any]) -> tuple[ConfigChange, ...]:
    changes = [_change_record(item) for item in changes_to_confirm(new, current)]
    seen = {item.path for item in changes}
    for item in _diff_settings(new, current):
        if item.path not in seen:
            changes.append(item)
            seen.add(item.path)
    return tuple(changes)


def _dropped_changes(new: Mapping[str, Any], current: Mapping[str, Any]) -> tuple[ConfigChange, ...]:
    dropped = dropped_names(new, current)
    result: list[ConfigChange] = []
    for section in ("providers", "credentials"):
        for name in dropped.get(section, []):
            result.append(
                ConfigChange(
                    path=f"{section}.{name}",
                    text=f"{section} removed",
                    kind=section,
                )
            )
    return tuple(result)


def _current_mapping() -> dict[str, Any]:
    current_file = read_config_file()
    try:
        loaded = yaml.safe_load(current_file.text)
    except yaml.YAMLError:
        return {}
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        return {}
    return loaded


def _preview_starter() -> PullResult:
    from snodo.cli.commands import config_pull_cmd
    from snodo.infrastructure.cloud_config_client import CloudConfigError

    try:
        current = _current_mapping()
    except Exception:
        return PullResult(
            False, False, False, False, False, False,
            "The config file could not be read.",
        )
    url = config_pull_cmd.resolve_cloud_urls(current)["config"]["url"]
    if not url:
        return PullResult(
            False, False, False, False, False, False,
            "This cloud deployment has no shared config address.",
        )
    try:
        credential, is_oauth = config_pull_cmd.resolve_cloud_credential(current)
    except Exception:
        credential, is_oauth = None, True
    if not is_oauth or not isinstance(credential, str) or not credential.strip():
        return PullResult(
            False, False, False, False, False, True, _NEEDS_SIGN_IN,
        )
    try:
        shared = config_pull_cmd.fetch_shared_config(
            url, credential, name=_STARTER_CONFIG,
        )
    except CloudConfigError as error:
        reason = _redact(str(error)).lower()
        if "not found" in reason or "404" in reason:
            return PullResult(
                False, False, False, False, True, False, _NO_STARTER,
            )
        return PullResult(
            False, False, False, False, False, False,
            "The cloud config 'starter' could not be fetched.",
        )
    except Exception:
        return PullResult(
            False, False, False, False, False, False,
            "The cloud config 'starter' could not be fetched.",
        )
    document = shared if isinstance(shared, dict) else shared.document
    new_config = build_config(document, current)
    text = yaml.safe_dump(new_config, default_flow_style=False, sort_keys=False)
    if validate_config_text(text):
        return PullResult(
            False, False, False, False, False, False,
            "The cloud config 'starter' is not valid.",
        )
    if new_config == current:
        return PullResult(
            True, False, True, False, False, False,
            "Your config already matches the cloud config 'starter'.",
        )
    return PullResult(
        True,
        False,
        False,
        True,
        False,
        False,
        "The cloud config 'starter' would change your config; "
        "your agreement is needed before it replaces the file.",
        changes=_all_changes(new_config, current),
        dropped=_dropped_changes(new_config, current),
        missing=tuple(missing_keys(new_config)),
    )


def _parse_backup(output: str) -> str | None:
    for line in output.splitlines():
        if line.startswith("Backup: "):
            value = line.removeprefix("Backup: ").strip()
            if value:
                return value
    return None


def pull_starter_config(*, agreed: bool = False) -> PullResult:
    """Pull the cloud config named ``starter``; replace only when agreed.

    Without :func:`agreed` this only fetches and compares. With ``agreed`` it
    calls the existing config pull command, which keeps a backup and applies
    the same validation and write path as ``snodo config pull``.
    """
    if not agreed:
        return _preview_starter()

    from snodo.cli.commands import config_pull_cmd

    try:
        current = _current_mapping()
    except Exception:
        current = {}
    try:
        code, out, err = _capture(
            lambda: config_pull_cmd.config_pull_command(
                named_config=_STARTER_CONFIG, yes=True,
            )
        )
    except Exception:
        return PullResult(
            False, False, False, False, False, False,
            "The cloud config 'starter' could not be applied.",
        )
    output = f"{out}\n{err}"
    lower = output.lower()
    if code == 0:
        turn_limit_set = False
        try:
            turn_limit_set = _ensure_coder_turn_limit(ConfigManager(config_dir=_home(None)))
        except Exception:
            turn_limit_set = False
        try:
            new_config = _current_mapping()
        except Exception:
            new_config = {}
        note = f"\n{_TURN_LIMIT_SENTENCE}" if turn_limit_set else ""
        if "unchanged" in lower:
            return PullResult(
                True,
                turn_limit_set,
                True,
                False,
                False,
                False,
                "Your config already matches the cloud config 'starter'." + note,
                changes=_all_changes(new_config, current) if turn_limit_set else (),
                max_tool_turns_set=turn_limit_set,
            )
        return PullResult(
            True,
            True,
            False,
            False,
            False,
            False,
            "Your config now uses the cloud config 'starter'." + note,
            changes=_all_changes(new_config, current),
            dropped=_dropped_changes(new_config, current),
            missing=tuple(missing_keys(new_config)),
            backup=_parse_backup(output),
            max_tool_turns_set=turn_limit_set,
        )
    if "not found" in lower or "no default shared config" in lower:
        return PullResult(
            False, False, False, False, True, False, _NO_STARTER,
        )
    if "not signed in" in lower or "cannot pull" in lower or "snodo cloud login" in lower:
        return PullResult(
            False, False, False, False, False, True, _NEEDS_SIGN_IN,
        )
    if "not valid" in lower or "hint:" in lower:
        return PullResult(
            False, False, False, False, False, False,
            "The cloud config 'starter' is not valid.",
        )
    if "no shared config address" in lower:
        return PullResult(
            False, False, False, False, False, False,
            "This cloud deployment has no shared config address.",
        )
    return PullResult(
        False, False, False, False, False, False,
        "The cloud config 'starter' could not be applied.",
    )


def _supports_tools(model: str) -> bool:
    """Best-effort tool-calling capability from local model metadata."""
    info = None
    try:
        from snodo.infrastructure import model_catalog

        if model_catalog.get_cached_catalog() is not None:
            info = model_catalog.lookup(model)
    except Exception:
        info = None
    if isinstance(info, Mapping) and info.get("found"):
        return bool(info.get("tool_call"))
    try:
        import litellm

        litellm.suppress_debug_info = True
        return bool(litellm.supports_function_calling(model=model))
    except Exception:
        return False


def _choice_from_info(info: Any, provider: str) -> ModelChoice:
    model_id = str(getattr(info, "id", "") or getattr(info, "model", "") or "")
    full = str(
        getattr(info, "full_string", "") or getattr(info, "model", "") or model_id
    )
    name = str(getattr(info, "display_name", "") or getattr(info, "name", "") or model_id)
    context = getattr(info, "context_window", 0)
    if isinstance(context, bool) or not isinstance(context, int):
        context = 0
    tools = None
    for field in ("supports_tools", "tools"):
        value = getattr(info, field, None)
        if isinstance(value, bool):
            tools = value
            break
    if tools is None:
        parameters = getattr(info, "supported_parameters", None)
        if isinstance(parameters, (list, tuple, set)):
            tools = "tools" in parameters
    if tools is None:
        tools = _supports_tools(full)
    free = provider == "openrouter" and (
        model_id.endswith(":free") or full.endswith(":free")
    )
    return ModelChoice(
        id=model_id,
        model=full,
        name=name,
        provider=provider,
        tools=bool(tools),
        free=free,
        context_window=context,
    )


def _ensure_coder_turn_limit(manager: ConfigManager) -> bool:
    """Set llm.coder.max_tool_turns to 30 only when the config has no value."""
    config = manager.load()
    llm = config.get("llm") if isinstance(config, Mapping) else None
    coder = llm.get("coder") if isinstance(llm, Mapping) else None
    if isinstance(coder, Mapping) and coder.get("max_tool_turns") is not None:
        return False
    manager.set_value(("llm", "coder", "max_tool_turns"), _CODER_TURN_LIMIT)
    return True


def ensure_coder_turn_limit(home: str | Path | None = None) -> bool:
    """Ensure the own-key coder turn limit on the selected config."""
    directory = _home(home)
    return _ensure_coder_turn_limit(ConfigManager(config_dir=directory))


def _clean_model(value: str | None) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _role_already_named(manager: ConfigManager, role: str) -> bool:
    config = manager.load()
    llm = config.get("llm") if isinstance(config, Mapping) else None
    if not isinstance(llm, Mapping):
        return False
    if role == "recon":
        section = llm.get("recon")
        if not isinstance(section, Mapping):
            return False
        models = section.get("models")
        return isinstance(models, list) and any(
            (isinstance(item, str) and item.strip())
            or (isinstance(item, Mapping) and item.get("model"))
            for item in models
        )
    section = llm.get(role)
    if not isinstance(section, Mapping):
        return False
    value = section.get("model")
    return isinstance(value, str) and bool(value.strip())


def _write_role_models(
    manager: ConfigManager,
    coder_model: str | None,
    validator_model: str | None,
    classifier_model: str | None,
) -> tuple[str | None, str | None, str | None, str | None]:
    coder = _clean_model(coder_model)
    validator = _clean_model(validator_model)
    if coder is not None:
        manager.set_value(("llm", "coder", "model"), coder)
    if validator is not None:
        manager.set_value(("llm", "validator", "model"), validator)

    classifier = None
    if not _role_already_named(manager, "classifier"):
        classifier = _clean_model(classifier_model) or validator
        if classifier is not None:
            manager.set_value(("llm", "classifier", "model"), classifier)

    recon = None
    if not _role_already_named(manager, "recon") and validator is not None:
        manager.set_value(("llm", "recon", "models"), [validator])
        recon = validator

    return (
        coder or None,
        validator or None,
        classifier,
        recon,
    )


def use_own_key(
    provider: str,
    key: str,
    *,
    coder_model: str | None = None,
    validator_model: str | None = None,
    classifier_model: str | None = None,
    home: str | Path | None = None,
) -> OwnKeyResult:
    """Store an own API key and write the chosen role models.

    The key is stored through the same ``ConfigManager.add_key`` path used by
    ``snodo config add``, and the role models through the same ``set_value``
    path used by ``snodo config set``. The provider's models are returned with
    tool-calling models first; OpenRouter's ``:free`` models are marked free.
    """
    directory = _home(home)
    manager = ConfigManager(config_dir=directory)
    provider_name = provider.strip() if isinstance(provider, str) else ""
    if provider_name == "snodo-cloud":
        return OwnKeyResult(
            False,
            provider_name,
            False,
            (),
            message="Use snodo cloud sign-in for snodo-cloud, or choose another provider.",
        )
    try:
        manager.add_key(provider_name, key)
    except Exception as error:
        return OwnKeyResult(
            False,
            provider_name,
            False,
            (),
            message=_redact(str(error), key) or "The key could not be stored.",
        )
    turn_limit_set = False
    try:
        coder, validator, classifier, recon = _write_role_models(
            manager, coder_model, validator_model, classifier_model,
        )
        turn_limit_set = _ensure_coder_turn_limit(manager)
    except Exception as error:
        return OwnKeyResult(
            False,
            provider_name,
            True,
            (),
            message=_redact(str(error), key) or "The chosen models could not be saved.",
        )
    models: list[ModelChoice] = []
    base_message = "The key was stored."
    try:
        providers = manager.get_providers()
        pc = providers.get(provider_name)
        if pc is not None:
            found = discover_models({provider_name: pc}, force_refresh=True)
            models = [_choice_from_info(info, provider_name) for info in found]
    except Exception as error:
        detail = _redact(str(error), key)
        base_message = "The key was stored, but the provider's models could not be listed."
        if detail:
            base_message = f"{base_message} {detail}"
    if not models:
        if base_message == "The key was stored.":
            base_message = "The key was stored, but no models could be listed for this provider."
    else:
        models.sort(key=lambda choice: (not choice.tools, choice.model.lower()))
    message = base_message
    if turn_limit_set:
        message = f"{base_message}\n{_TURN_LIMIT_SENTENCE}"
    return OwnKeyResult(
        True,
        provider_name,
        True,
        tuple(models),
        coder_model=coder,
        validator_model=validator,
        classifier_model=classifier,
        message=message,
        max_tool_turns_set=turn_limit_set,
        recon_model=recon,
    )


_FREE_LIMIT_WORDS = (
    "allowance",
    "quota",
    "used up",
    "exhausted",
    "limit",
    "exceeded",
    "per day",
    "per hour",
    "per minute",
    "credits",
)
_RENEWAL_RE = re.compile(
    r"(?i)\b(?P<keyword>renews?|renewal|resets?|refills?|available again|back|"
    r"try again|retry)\b\s*(?:(?P<prep>at|on|in|by|after)\b)?\s*"
    r"(?P<when>[^.;\n,)]{1,80})"
)


def _is_free_allowance(reason: str) -> bool:
    lower = reason.lower()
    return "free" in lower and any(word in lower for word in _FREE_LIMIT_WORDS)


def _renewal_time(reason: str) -> str | None:
    match = _RENEWAL_RE.search(reason)
    if not match:
        return None
    when = match.group("when").strip().strip(".,;:)(")
    if not when:
        return None
    prep = match.group("prep")
    if prep:
        return f"{prep.lower()} {when}"
    return f"at {when}"


def _role_sentence(result: Any, reason: str) -> tuple[str, bool, str | None]:
    raw_role = str(getattr(result, "role", "") or "model")
    role = _ROLE_LABELS.get(raw_role, raw_role)
    model = str(getattr(result, "model", "") or getattr(result, "name", "") or "model")
    answered = getattr(result, "answered", None)
    if answered is True:
        return f"{role} ({model}) answered.", False, None
    if answered is None:
        return f"{role} ({model}) could not be checked.", False, None
    if _is_free_allowance(reason):
        renewal = _renewal_time(reason)
        sentence = f"{role} ({model}) did not answer: the free allowance is used up"
        if renewal:
            sentence = f"{sentence}; it renews {renewal}"
        return f"{_single_line(sentence)}.", True, renewal
    detail = _single_line(reason)
    if detail:
        return f"{role} ({model}) did not answer: {detail}", False, None
    return f"{role} ({model}) did not answer.", False, None


def _redact_model_reason(reason: Any, model: str) -> str:
    try:
        from snodo.cli.commands.models_check import _redact_key_material

        return _redact_key_material(reason, model)
    except Exception:
        return _redact(reason)


def _drop_missing_protocol() -> bool:
    """Whether this run is outside a project with a protocol file."""
    try:
        from snodo.infrastructure.paths import resolve_project_root

        root = resolve_project_root()
    except Exception:
        return True
    if not root:
        return True
    try:
        return not (Path(root) / ".snodo" / "protocol.yml").is_file()
    except Exception:
        return True


def _forward_check_output(text: str, stream: Any, drop_missing_protocol: bool) -> None:
    """Show real check output, dropping only a missing-project protocol notice."""
    if not text:
        return
    kept: list[str] = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if drop_missing_protocol and (
            stripped.startswith("Error: Protocol file not found:")
            or stripped == "Run 'snodo init' to create default protocol."
        ):
            continue
        kept.append(line)
    if kept:
        stream.write("".join(kept))


def check_models(
    home: str | Path | None = None,
    *,
    configured_models: Callable[[], list[tuple[str, str]]] | None = None,
    canary_call: Callable[..., Any] | None = None,
) -> CheckResult:
    """Run the existing model check, remember a good result and return lines.

    The check is the same one ``snodo models --check`` makes. A good result
    (every configured model answered) is saved in ``start.json`` together with
    the config fingerprint through :mod:`snodo.start.memory`.
    """
    from snodo.cli.commands.models_check import collect_model_check_results

    if configured_models is None:
        from snodo.cli.commands.models_cmd import _configured_models

        configured_models = _configured_models
    if canary_call is None:
        from snodo.cli.commands.models_cmd import _run_canary_call

        canary_call = _run_canary_call

    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        results = collect_model_check_results(configured_models, canary_call)
    drop_missing_protocol = _drop_missing_protocol()
    _forward_check_output(out.getvalue(), sys.stdout, drop_missing_protocol)
    _forward_check_output(err.getvalue(), sys.stderr, drop_missing_protocol)
    roles: list[RoleCheck] = []
    for result in results:
        role_name = str(getattr(result, "role", "") or "")
        if role_name == "jev":
            continue
        model = str(getattr(result, "model", "") or getattr(result, "name", "") or "")
        reason = _redact_model_reason(getattr(result, "reason", "") or "", model)
        sentence, allowance_used, renews_at = _role_sentence(result, reason)
        sentence = _single_line(_redact(sentence))
        roles.append(
            RoleCheck(
                role=role_name,
                model=model,
                answered=getattr(result, "answered", None),
                sentence=sentence,
                reason=_single_line(reason),
                allowance_used=allowance_used,
                renews_at=renews_at,
            )
        )

    ok = not any(item.answered is False for item in roles)
    good = ok and bool(roles) and all(item.answered is True for item in roles)
    remembered = False
    if good:
        directory = _home(home)
        try:
            memory = load_start(directory)
            save_start(
                replace(
                    memory,
                    models_checked_at=time.time(),
                    models_fingerprint=config_fingerprint(directory),
                ),
                directory,
            )
            remembered = True
        except Exception:
            remembered = False
    return CheckResult(ok=ok, remembered=remembered, roles=tuple(roles))
