"""Glue for the getting-started Models step.

This module connects the screens of the getting-started flow to the functions
that already exist for signing in, storing an own key, listing a provider's
models and checking the configured models. Every function returns plain data
for a screen to show; none prints or asks a question. A key is never put in a
result, and the own-key way never contacts snodo cloud.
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

from snodo.config import ConfigManager
from snodo.infrastructure.model_discovery import discover_models
from snodo.paths import resolve_home
from snodo.start.memory import config_fingerprint, load_start, save_start

__all__ = [
    "CheckResult",
    "ModelChoice",
    "OFFERED_PROVIDERS",
    "OwnKeyResult",
    "RoleCheck",
    "RoleUpdate",
    "SignInResult",
    "check_models",
    "config_findings",
    "configured_model_choices",
    "ensure_coder_turn_limit",
    "invalid_config_sentence",
    "provider_choices",
    "remember_models_check",
    "set_role_models",
    "sign_in",
    "use_own_key",
]

#: Provider names offered by name, in alphabetical order. No provider is
#: recommended; any other configured provider is accepted as well.
OFFERED_PROVIDERS = ("anthropic", "deepseek", "google", "openai", "openrouter")
_CODER_TURN_LIMIT = 30
_TURN_LIMIT_SENTENCE = f"Coder turn limit set to {_CODER_TURN_LIMIT}."
_ROLE_LABELS = {
    "coder": "writes the code",
    "validator": "checks the work",
    "classifier": "sorts the work",
    "recon": "looks around the code",
}
_NEEDED_ROLES = ("coder", "validator", "classifier")
_ROLE_SETTINGS = {
    "coder": "llm.coder.model",
    "validator": "llm.validator.model",
    "classifier": "llm.classifier.model",
    "recon": "llm.recon.models",
}


@dataclass(frozen=True)
class SignInResult:
    """Whether the browser sign-in completed."""

    ok: bool
    signed_in: bool
    cancelled: bool
    message: str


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
    listed_models: tuple[ModelChoice, ...] = ()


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
    needed: bool = True
    command: str = ""


@dataclass(frozen=True)
class CheckResult:
    """The model check result with one line per configured role."""

    ok: bool
    remembered: bool
    roles: tuple[RoleCheck, ...]

    @property
    def lines(self) -> tuple[str, ...]:
        return tuple(item.sentence for item in self.roles)

    @property
    def commands(self) -> tuple[str, ...]:
        return tuple(item.command for item in self.roles if item.command)


@dataclass(frozen=True)
class RoleUpdate:
    """The outcome of writing chosen models for failed roles."""

    ok: bool
    changes: tuple[tuple[str, str, str], ...]
    message: str = ""
    findings: tuple[dict[str, str], ...] = ()
    config_path: str = ""


def _home(home: str | Path | None) -> Path:
    return resolve_home() if home is None else Path(home).expanduser()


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
    listed: list[ModelChoice] = []
    base_message = "The key was stored."
    try:
        providers = manager.get_providers()
        pc = providers.get(provider_name)
        if pc is not None:
            found = discover_models({provider_name: pc}, force_refresh=True)
            listed = [_choice_from_info(info, provider_name) for info in found]
            models = list(listed)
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
        listed_models=tuple(listed),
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


_TURN_PREFIX_RE = re.compile(r"(?i)^\s*(?:turn\s+\d+\s+failed\s*:\s*)+")
_URL_RE = re.compile(
    r"(?i)\b(?:https?://|www\.)[^\s,;)]+|"
    r"\b(?:[a-z0-9-]+\.)+(?:com|dev|ai|io|org|net|co|cloud|app)(?:/[^\s,;)]*)?"
)
_EMAIL_RE = re.compile(r"\b[^\s@]+@[^\s@]+\b")
_ACCOUNT_ID_RE = re.compile(
    r"(?i)\b(?:account|acct|org|organization|workspace|project|user|team|key)"
    r"[_-]?(?:id)?\s*[:=]\s*[A-Za-z0-9_.-]{3,}\b|"
    r"\b(?:account|acct|org|organization|workspace|project|user|team)"
    r"(?:\s+id)?\s+[A-Za-z0-9_-]{4,}\b|"
    r"\b(?:acct|account|org|user|team|workspace|project)[-_][A-Za-z0-9]{4,}\b"
)
_ERROR_CLASS_RE = re.compile(r"\b[A-Za-z_][\w]*(?:Error|Exception)\b\s*[-:]?\s*")
_EXCEPTION_WORD_RE = re.compile(r"(?i)\b(?:litellm|exception)\b[._:-]?\s*")
_LIBRARY_DOT_RE = re.compile(
    r"(?i)\b(?:litellm|openai|anthropic|google|deepseek|openrouter|ollama)\."
)
_LEADING_JUNK_RE = re.compile(r"^[\s.:;,-]+")
_UNREACHABLE_RE = re.compile(
    r"(?i)(?:apiconnectionerror|serviceunavailableerror|timeouterror|"
    r"apitimeouterror|connection\s*error|connectionerror|"
    r"could\s+not\s+connect|couldn't\s+connect|cannot\s+connect|"
    r"failed\s+to\s+connect|connection\s+refused|"
    r"could\s+not\s+be\s+reached|not\s+reachable|"
    r"name\s+or\s+service\s+not\s+known|nodename\s+nor\s+servname|"
    r"temporary\s+failure\s+in\s+name\s+resolution|getaddrinfo|"
    r"network\s+is\s+unreachable|no\s+route\s+to\s+host|"
    r"connection\s+reset|server\s+disconnected|service\s+unavailable|"
    r"bad\s+gateway|gateway\s+timeout|timed\s+out|time\s*out|"
    r"timeout|unreachable|econnrefused|enotfound|etimedout|\bdns\b|"
    r"\b50[234]\b)"
)
_REFUSED_RE = re.compile(
    r"(?i)(?:\b401\b|\b403\b|unauthori[sz]ed|unauthenticated|"
    r"invalid\s+(?:api[\s_-]?|x-api-)?key|incorrect\s+api[\s_-]?key|"
    r"api[\s_-]?key\s+(?:is\s+)?invalid|api[\s_-]?key\s+is\s+not\s+valid|"
    r"invalid[_-]api[_-]key|authentication\s+(?:failed|error)|"
    r"authenticationerror|key\s+(?:was|is)\s+refused|"
    r"api[\s_-]?key\s+(?:was\s+)?rejected|invalid\s+key|"
    r"permission\s*denied|permissiondenied|\bforbidden\b|"
    r"authorization\s+(?:failed|error)|auth(?:entication)?\s+failed)"
)


def _is_ended_subscription(reason: str) -> bool:
    lower = reason.lower()
    if "subscription" in lower or "plan" in lower:
        if any(
            word in lower
            for word in (
                "ended",
                "expired",
                "inactive",
                "cancel",
                "no longer",
                "not active",
                "is over",
                "has end",
            )
        ):
            return True
    return any(
        phrase in lower
        for phrase in (
            "subscription ended",
            "subscription has ended",
            "subscription is over",
        )
    )


def _provider_words(reason: str) -> str:
    """Keep the provider's own words, without library, class or secret text."""
    value = _redact(reason)
    value = _TURN_PREFIX_RE.sub("", value)
    value = _URL_RE.sub("", value)
    value = _EMAIL_RE.sub("", value)
    value = _ACCOUNT_ID_RE.sub("", value)
    value = _LIBRARY_DOT_RE.sub("", value)
    value = _ERROR_CLASS_RE.sub("", value)
    value = _EXCEPTION_WORD_RE.sub("", value)
    value = value.replace("litellm", "").replace("Litellm", "")
    value = re.sub(r"\s+", " ", value)
    value = _LEADING_JUNK_RE.sub("", value).strip()
    return value.strip(" -:;,")


def _plain_reason(reason: str) -> tuple[str, bool, str | None]:
    """Turn a raw check failure into plain words and safe provider text."""
    if _is_ended_subscription(reason):
        return "The subscription for this key has ended.", False, None
    if _is_free_allowance(reason):
        renewal = _renewal_time(reason)
        sentence = "The free allowance is used up"
        if renewal:
            sentence = f"{sentence}; it renews {renewal}"
        return f"{sentence}.", True, renewal
    if _UNREACHABLE_RE.search(reason):
        return "The server could not be reached.", False, None
    if _REFUSED_RE.search(reason):
        return "The key was refused.", False, None
    return _provider_words(reason), False, None


def _finish_reason_sentence(reason: str) -> str:
    value = _single_line(reason)
    if not value:
        return ""
    if value[-1] not in ".!?":
        value += "."
    return value


def _role_sentence(
    result: Any,
    reason: str,
    *,
    needed: bool = True,
) -> tuple[str, bool, str | None]:
    raw_role = str(getattr(result, "role", "") or "model")
    role = _ROLE_LABELS.get(raw_role, raw_role)
    model = str(getattr(result, "model", "") or getattr(result, "name", "") or "model")
    answered = getattr(result, "answered", None)
    if answered is True:
        return f"{role} ({model}) answered.", False, None
    if answered is None:
        return f"{role} ({model}) could not be checked.", False, None
    plain, allowance_used, renewal = _plain_reason(reason)
    reason_sentence = _finish_reason_sentence(_redact(plain))
    if not reason_sentence:
        return f"{role} ({model}) did not answer.", allowance_used, renewal
    return (
        f"{reason_sentence} {role} ({model}) did not answer.",
        allowance_used,
        renewal,
    )


def _role_command(role: str, answered: bool | None) -> str:
    if answered is True:
        return ""
    setting = _ROLE_SETTINGS.get(role, f"llm.{role}.model")
    return f"snodo config set {setting} <model>"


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


def config_findings(home: str | Path | None = None) -> tuple[dict[str, str], ...]:
    """Return the config's validation findings, never raising to the screen."""
    try:
        from snodo.config_validation import validate_config

        manager = ConfigManager(config_dir=_home(home))
        return tuple(validate_config(manager))
    except Exception:
        return ()


def invalid_config_sentence(findings: Any) -> str:
    """Make one plain sentence from the first config validation finding."""
    rows = list(findings or ())
    first = rows[0] if rows else {}
    key = (
        first.get("path")
        or first.get("key")
        or first.get("section")
        or "$"
    )
    message = first.get("message") or "Invalid value."
    hint = first.get("hint") or ""
    sentence = f"The config is not valid. {key}: {message}"
    if hint:
        sentence = f"{sentence} Hint: {hint}"
    more = len(rows) - 1
    if more == 1:
        sentence = f"{sentence} There is 1 more finding."
    elif more > 1:
        sentence = f"{sentence} There are {more} more findings."
    return sentence


def configured_model_choices(
    home: str | Path | None = None,
) -> tuple[ModelChoice, ...]:
    """List models of the configured providers for a replacement choice."""
    directory = _home(home)
    try:
        manager = ConfigManager(config_dir=directory)
        config = manager.load()
        providers = manager.get_providers()
        raw = config.get("providers") if isinstance(config, Mapping) else None
        names = (
            [name for name in raw if isinstance(name, str) and name in providers]
            if isinstance(raw, Mapping)
            else []
        )
        configured = {name: providers[name] for name in names}
        if not configured:
            return ()
        found = discover_models(configured, force_refresh=False)
    except Exception:
        return ()
    choices: list[ModelChoice] = []
    seen: set[str] = set()
    for info in found:
        try:
            provider = str(getattr(info, "provider", "") or "")
            full = str(
                getattr(info, "full_string", "")
                or getattr(info, "model", "")
                or getattr(info, "id", "")
            )
            if not provider and full:
                provider = ConfigManager.provider_for_model(full) or ""
            if provider and provider not in configured:
                continue
            choice = _choice_from_info(info, provider)
        except Exception:
            continue
        key = choice.model.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        choices.append(choice)
    return tuple(choices)


def _current_role_model(manager: ConfigManager, role: str) -> str:
    config = manager.load()
    llm = config.get("llm") if isinstance(config, Mapping) else None
    section = llm.get(role) if isinstance(llm, Mapping) else None
    value = section.get("model") if isinstance(section, Mapping) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    default_model = config.get("model") if isinstance(config, Mapping) else None
    return str(default_model or "")


def _restore_config_bytes(path: Path, original: bytes | None) -> None:
    try:
        if original is None:
            if path.exists():
                path.unlink()
            return
        path.write_bytes(original)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    except OSError:
        return


def set_role_models(
    models: Mapping[str, str],
    *,
    home: str | Path | None = None,
) -> RoleUpdate:
    """Write chosen role models through the same ``ConfigManager.set_value``
    path used by ``snodo config set``, and only when the config is valid."""
    directory = _home(home)
    manager = ConfigManager(config_dir=directory)
    path = Path(manager.config_path)
    findings = config_findings(directory)
    if findings:
        return RoleUpdate(
            False,
            (),
            invalid_config_sentence(findings),
            findings,
            str(path),
        )
    wanted: list[tuple[str, str]] = []
    for role, value in models.items():
        role_name = str(role or "").strip()
        if role_name not in _NEEDED_ROLES:
            return RoleUpdate(
                False, (), f"Unknown role: {role_name}", (), str(path),
            )
        model = _clean_model(value)
        if model is None:
            return RoleUpdate(
                False, (), "The model name is empty.", (), str(path),
            )
        wanted.append((role_name, model))
    if not wanted:
        return RoleUpdate(True, (), "", (), str(path))
    try:
        original = path.read_bytes() if path.exists() else None
    except OSError as error:
        message = _redact(str(error)) or "The config could not be read."
        return RoleUpdate(False, (), message, (), str(path))
    try:
        old_models = {
            role: _current_role_model(manager, role) for role, _model in wanted
        }
        for role, model in wanted:
            manager.set_value(("llm", role, "model"), model)
        after = config_findings(directory)
        if after:
            _restore_config_bytes(path, original)
            return RoleUpdate(
                False,
                (),
                invalid_config_sentence(after),
                after,
                str(path),
            )
    except Exception as error:
        _restore_config_bytes(path, original)
        message = _redact(str(error)) or "The chosen models could not be saved."
        return RoleUpdate(False, (), message, (), str(path))
    changes = tuple(
        (role, old_models.get(role, ""), model) for role, model in wanted
    )
    return RoleUpdate(True, changes, "", (), str(path))


def remember_models_check(home: str | Path | None = None) -> bool:
    """Remember that every needed model answered for the current config."""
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
        return True
    except Exception:
        return False


def check_models(
    home: str | Path | None = None,
    *,
    configured_models: Callable[[], list[tuple[str, str]]] | None = None,
    canary_call: Callable[..., Any] | None = None,
    roles: tuple[str, ...] | list[str] | None = None,
) -> CheckResult:
    """Run the existing model check, remember a good result and return lines.

    The check is the same one ``snodo models --check`` makes. A good result
    (every configured model answered) is saved in ``start.json`` together with
    the config fingerprint through :mod:`snodo.start.memory`. When *roles* is
    given, only those roles are checked; the caller remembers the result after
    combining it with the roles that already answered.
    """
    from snodo.cli.commands.models_check import collect_model_check_results

    if configured_models is None:
        from snodo.cli.commands.models_cmd import _configured_models

        configured_models = _configured_models
    if canary_call is None:
        from snodo.cli.commands.models_cmd import _run_canary_call

        canary_call = _run_canary_call
    if roles is not None:
        wanted_roles = {str(role) for role in roles}
        all_configured = configured_models

        def configured_models() -> list[tuple[str, str]]:
            return [
                (role, model)
                for role, model in all_configured()
                if role in wanted_roles
            ]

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
        needed = role_name in _NEEDED_ROLES
        answered = getattr(result, "answered", None)
        sentence, allowance_used, renews_at = _role_sentence(
            result, reason, needed=needed,
        )
        sentence = _single_line(_redact(sentence))
        plain_reason, _allowance, _renewal = _plain_reason(reason)
        stored_reason = (
            _single_line(_redact(plain_reason))
            if answered is not True
            else _single_line(_redact_model_reason(reason, model))
        )
        roles.append(
            RoleCheck(
                role=role_name,
                model=model,
                answered=answered,
                sentence=sentence,
                reason=stored_reason,
                allowance_used=allowance_used,
                renews_at=renews_at,
                needed=needed,
                command=_role_command(role_name, answered),
            )
        )

    by_role: dict[str, list[RoleCheck]] = {}
    for item in roles:
        by_role.setdefault(item.role, []).append(item)
    failed_needed = any(
        role in by_role
        and not any(item.answered is True for item in by_role[role])
        for role in _NEEDED_ROLES
    )
    ok = not failed_needed
    good = all(
        any(item.answered is True for item in by_role.get(role, ()))
        for role in _NEEDED_ROLES
    )
    remembered = False
    if good:
        remembered = remember_models_check(home)
    return CheckResult(ok=ok, remembered=remembered, roles=tuple(roles))
