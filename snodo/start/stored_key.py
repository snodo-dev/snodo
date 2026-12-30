"""Find a model that answers with a key that is already stored.

After ``snodo config add <provider>`` the key is on disk, so a page that never
sees the key can still try the provider's models and save the first that
answers for every role. This is the own-key part of the terminal guide with
the stored key in hand: no question, no screen and no route.

No function here returns, prints or puts a key in a line. Nothing here imports
from :mod:`snodo.cli`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from snodo.config import ConfigManager
from snodo.start import free_models, models_step
from snodo.start.model_probe import _seconds_text, _short_models, probe_model

__all__ = [
    "ModelAttempt",
    "PrepareResult",
    "has_stored_key",
    "prepare_models",
]

_OTHER_PROVIDER_LIMIT = 5


@dataclass(frozen=True)
class ModelAttempt:
    """One model that was tried; it never carries a key."""

    model: str
    reason: str = ""


@dataclass(frozen=True)
class PrepareResult:
    """The outcome of finding a model that answers with the stored key."""

    ok: bool
    model: str | None
    message: str
    refused_key: bool = False
    attempts: tuple[ModelAttempt, ...] = ()

    @property
    def chosen_model(self) -> str | None:
        return self.model


def has_stored_key(provider: str) -> bool:
    """Return whether a usable key for *provider* is stored; makes no call."""
    name = provider.strip() if isinstance(provider, str) else ""
    if not name:
        return False
    try:
        manager = ConfigManager()
        providers = manager.get_providers()
        pc = providers.get(name)
    except Exception:
        return False
    if pc is None:
        return False
    auth = getattr(pc, "auth", "") or ""
    if auth == "chatgpt-oauth":
        try:
            from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

            return chatgpt_sign_in_state() is not None
        except Exception:
            return False
    api_key = getattr(pc, "api_key", "") or ""
    if isinstance(api_key, str) and api_key.strip():
        if api_key.startswith("@keys/"):
            key_name = api_key.removeprefix("@keys/").removesuffix(".key")
            try:
                from snodo.provider_key_files import provider_file

                return provider_file(key_name).exists()
            except Exception:
                return False
        return True
    reference = getattr(pc, "api_key_ref", "") or ""
    if isinstance(reference, str) and reference.strip():
        value = reference.strip()
        if value.startswith("env:"):
            return bool(os.environ.get(value[4:].strip()))
        # A command reference is stored, but reading it must not run anything.
        return True
    env_name = getattr(pc, "api_key_env", "") or ""
    if isinstance(env_name, str) and env_name:
        return bool(os.environ.get(env_name))
    return False


def _stored_key(provider: str) -> str | None:
    """Resolve the stored key for the probe; it stays local to this module."""
    try:
        key = ConfigManager().get_key(provider)
    except Exception:
        return None
    if isinstance(key, str) and key.strip():
        return key.strip()
    return None


def _safe_line(text: Any, key: str) -> str:
    value = models_step._redact(text, key)
    value = " ".join(str(value or "").split())
    if len(value) > 240:
        value = value[:237] + "..."
    return value


def _emit(on_line: Callable[[str], None] | None, text: str, key: str) -> None:
    if on_line is None:
        return
    line = _safe_line(text, key)
    if not line:
        return
    try:
        on_line(line)
    except Exception:
        return


def _provider_choices(provider: str, choices: tuple[Any, ...]) -> list[Any]:
    wanted = provider.lower()
    prefix = f"{wanted}/"
    result: list[Any] = []
    for choice in choices:
        choice_provider = str(getattr(choice, "provider", "") or "")
        if choice_provider:
            if choice_provider.lower() != wanted:
                continue
            result.append(choice)
            continue
        model = str(getattr(choice, "model", "") or "").lower()
        choice_id = str(getattr(choice, "id", "") or "").lower()
        if model.startswith(prefix) or choice_id.startswith(prefix):
            result.append(choice)
    return result


def _candidates(provider: str) -> list[str]:
    try:
        listed = models_step.configured_model_choices()
    except Exception:
        listed = ()
    choices = _provider_choices(provider, tuple(listed or ()))
    entry = free_models.get_provider(provider)
    if entry is not None:
        name = entry.name
        names = _short_models(name, tuple(choices))
        if not names and not choices and name == "nvidia":
            fallback = free_models.fallback_model(name)
            if fallback:
                names = [fallback]
        return list(names)
    names: list[str] = []
    seen: set[str] = set()
    for choice in choices:
        if not bool(getattr(choice, "tools", False)):
            continue
        if free_models.is_non_chat_model(choice):
            continue
        model = str(getattr(choice, "model", "") or getattr(choice, "id", "") or "")
        if not model or model.lower() in seen:
            continue
        seen.add(model.lower())
        names.append(model)
        if len(names) >= _OTHER_PROVIDER_LIMIT:
            break
    return names


def _refusal_sentence(provider: str) -> str:
    entry = free_models.get_provider(provider)
    if entry is not None and entry.key_url:
        return (
            "The provider refused the key; get another key at "
            f"{entry.key_url}."
        )
    return "The provider refused the key; get another key."


def _restore_bytes(path: Path, original: bytes | None) -> None:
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


def _prepare_result(
    *,
    ok: bool,
    model: str | None,
    message: str,
    refused_key: bool = False,
    attempts: list[ModelAttempt] | None = None,
) -> PrepareResult:
    return PrepareResult(
        ok,
        model,
        message,
        refused_key,
        tuple(attempts or ()),
    )


def prepare_models(
    provider: str,
    on_line: Callable[[str], None] | None = None,
) -> PrepareResult:
    """Try the provider's models with its stored key and save the first answer.

    Each try is reported as one plain line through *on_line*. The first model
    that answers is saved for every role the way the terminal guide does, the
    coder's turn limit is set the same way, and the good result is remembered.
    A refused key stops at once; nothing is saved when no model answers or the
    config is not valid.
    """
    name = provider.strip() if isinstance(provider, str) else ""
    if not name:
        return _prepare_result(
            ok=False,
            model=None,
            message="No provider was given.",
        )

    findings = models_step.config_findings()
    if findings:
        return _prepare_result(
            ok=False,
            model=None,
            message=models_step.invalid_config_sentence(findings),
        )

    if not has_stored_key(name):
        return _prepare_result(
            ok=False,
            model=None,
            message=f"No key is stored for {name}.",
        )

    key = _stored_key(name)
    if key is None:
        return _prepare_result(
            ok=False,
            model=None,
            message=f"The stored key for {name} could not be read.",
        )

    attempts: list[ModelAttempt] = []
    candidates = _candidates(name)
    chosen: str | None = None
    refused = False
    timed_out = False

    for model in candidates:
        try:
            result = probe_model(model, key=key)
        except Exception as error:
            reason = _safe_line(str(error), key) or "did not answer"
            attempts.append(ModelAttempt(model, reason))
            _emit(on_line, f"{model}: {reason}", key)
            continue
        answered = bool(getattr(result, "answered", False))
        raw_reason = _safe_line(getattr(result, "reason", "") or "", key)
        if answered:
            seconds = getattr(result, "seconds", None)
            attempts.append(ModelAttempt(model, ""))
            _emit(
                on_line,
                f"{model} answered in {_seconds_text(seconds)} seconds.",
                key,
            )
            chosen = model
            break
        reason = raw_reason or "did not answer"
        attempts.append(ModelAttempt(model, reason))
        _emit(on_line, f"{model}: {reason}", key)
        if bool(getattr(result, "timed_out", False)):
            timed_out = True
        if bool(getattr(result, "refused_key", False)):
            refused = True
            break

    if refused:
        return _prepare_result(
            ok=False,
            model=None,
            message=_refusal_sentence(name),
            refused_key=True,
            attempts=attempts,
        )
    if chosen is None:
        if not candidates:
            message = f"No models are available to try for {name}."
        elif timed_out:
            message = "No model answered in time."
        else:
            message = "No model answered."
        return _prepare_result(
            ok=False,
            model=None,
            message=message,
            attempts=attempts,
        )

    manager = ConfigManager()
    path = Path(manager.config_path)
    try:
        original = path.read_bytes() if path.exists() else None
    except OSError as error:
        detail = _safe_line(str(error), key)
        message = "The chosen model could not be saved."
        if detail:
            message = f"{message} {detail}"
        return _prepare_result(
            ok=False,
            model=None,
            message=message,
            attempts=attempts,
        )
    try:
        models_step._write_role_models(manager, chosen, chosen, None)
        models_step._ensure_coder_turn_limit(manager)
        after = models_step.config_findings()
        if after:
            _restore_bytes(path, original)
            return _prepare_result(
                ok=False,
                model=None,
                message=models_step.invalid_config_sentence(after),
                attempts=attempts,
            )
    except Exception as error:
        _restore_bytes(path, original)
        detail = _safe_line(str(error), key)
        message = "The chosen model could not be saved."
        if detail:
            message = f"{message} {detail}"
        return _prepare_result(
            ok=False,
            model=None,
            message=message,
            attempts=attempts,
        )

    models_step.remember_models_check()
    return _prepare_result(
        ok=True,
        model=chosen,
        message=f"{chosen} answered and was saved for every role.",
        attempts=attempts,
    )
