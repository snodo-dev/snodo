"""Try a model once and return plain data; never ask, print or keep a key.

Providers, timeouts and the short lists come from
:mod:`snodo.start.free_models`; redaction uses :mod:`snodo.start.models_step`.
No function here imports from :mod:`snodo.cli`.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from snodo.start import free_models, models_step

__all__ = [
    "PROBE_TIMEOUT_SECONDS",
    "ProbeResult",
    "_short_models",
    "probe_model",
]

_DEFAULT_PROBE_TIMEOUT = free_models.PROBE_TIMEOUT_SECONDS
PROBE_TIMEOUT_SECONDS = _DEFAULT_PROBE_TIMEOUT

_PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "reply_ok",
        "description": "Reply with a short answer.",
        "parameters": {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
        },
    },
}


@dataclass(frozen=True)
class ProbeResult:
    """What one probe of one model found; it never carries a key."""

    model: str
    answered: bool
    seconds: float | None = None
    reason: str = ""
    timed_out: bool = False
    refused_key: bool = False
    got_answer: bool = False


def _probe_timeout() -> float:
    if PROBE_TIMEOUT_SECONDS != _DEFAULT_PROBE_TIMEOUT:
        return float(PROBE_TIMEOUT_SECONDS)
    return float(free_models.PROBE_TIMEOUT_SECONDS)


def _seconds_text(seconds: float | None) -> str:
    if seconds is None:
        return "0"
    value = f"{max(0.0, float(seconds)):.2f}".rstrip("0").rstrip(".")
    return value or "0"


def _safe_text(text: Any, key: str = "") -> str:
    value = str(text or "")
    if key:
        try:
            value = models_step._redact(value, key)
        except Exception:
            value = value.replace(key, "[redacted]")
    else:
        try:
            value = models_step._redact(value)
        except Exception:
            value = str(text or "")
    value = " ".join(value.split())
    if len(value) > 220:
        value = value[:217] + "..."
    return value


def _hide_key(text: Any, key: str) -> str:
    return _safe_text(text, key)


def _too_slow_reason(timeout: float) -> str:
    return f"too slow (no answer within {_seconds_text(timeout)} seconds)"


def _is_timeout_error(error: BaseException) -> bool:
    if isinstance(error, TimeoutError):
        return True
    name = type(error).__name__.lower()
    if "timeout" in name or "timedout" in name:
        return True
    lower = str(error).lower()
    return any(word in lower for word in ("timed out", "timeout", "time out"))


def _is_key_refused(error: BaseException) -> bool:
    lower = str(error).lower()
    markers = (
        "401",
        "unauthorized",
        "unauthenticated",
        "invalid api key",
        "incorrect api key",
        "api key is invalid",
        "api key is not valid",
        "invalid_api_key",
        "invalid_api_key_error",
        "authentication failed",
        "authentication error",
        "key was refused",
        "key is refused",
        "api key was rejected",
        "api key rejected",
        "invalid key",
    )
    return any(marker in lower for marker in markers)


def _is_closed_error(error: BaseException) -> bool:
    lower = str(error).lower()
    markers = (
        "404",
        "not found for account",
        "not found",
        "does not exist",
        "not available",
        "not available to this account",
        "closed to",
        "closed for",
        "no access to this model",
        "model is closed",
        "not enabled for",
        "403",
        "forbidden",
    )
    return any(marker in lower for marker in markers)


def _probe_failure(
    model: str,
    error: BaseException,
    elapsed: float,
    key: str,
    timeout: float,
) -> ProbeResult:
    if _is_timeout_error(error):
        return ProbeResult(
            model, False, elapsed, _too_slow_reason(timeout), timed_out=True,
        )
    if _is_key_refused(error):
        return ProbeResult(
            model, False, elapsed, "the key was refused", refused_key=True,
        )
    if _is_closed_error(error):
        return ProbeResult(
            model, False, elapsed, "closed to this account",
        )
    detail = _safe_text(error, key)
    reason = f"did not answer: {detail}" if detail else "did not answer"
    return ProbeResult(model, False, elapsed, reason)


def _probe_call(completion_fn: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
    try:
        return completion_fn(**kwargs)
    except Exception as error:
        lower = str(error).lower()
        if "tool_choice" in kwargs and (
            "tool_choice" in lower or "function calling" in lower
        ):
            retry = dict(kwargs)
            retry.pop("tool_choice", None)
            return completion_fn(**retry)
        raise


def probe_model(
    model: str,
    *,
    key: str = "",
    timeout: float | None = None,
    completion_fn: Callable[..., Any] | None = None,
) -> ProbeResult:
    """Ask *model* for one small answer with a tool call, within *timeout*."""
    from snodo.config import ConfigManager

    effective_timeout = _probe_timeout() if timeout is None else float(timeout)
    if completion_fn is None:
        import litellm

        completion_fn = litellm.completion

    try:
        litellm_model = ConfigManager.resolve_litellm_model(model)
    except Exception:
        litellm_model = model
    kwargs: dict[str, Any] = {
        "model": litellm_model,
        "messages": [
            {
                "role": "user",
                "content": "Reply with OK using the reply_ok tool.",
            }
        ],
        "tools": [_PROBE_TOOL],
        "tool_choice": {
            "type": "function",
            "function": {"name": "reply_ok"},
        },
        "max_tokens": 32,
        "temperature": 0.0,
        "timeout": effective_timeout,
    }
    try:
        manager = ConfigManager()
        api_key = key or manager.get_key_for_model(model)
        if api_key:
            kwargs["api_key"] = api_key
        api_base = ConfigManager.resolve_api_base(model)
        if api_base:
            kwargs["api_base"] = api_base
        extra_headers = ConfigManager.resolve_extra_headers(model)
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
    except Exception:
        if key:
            kwargs["api_key"] = key

    start = time.perf_counter()
    box: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def worker() -> None:
        try:
            answer = _probe_call(completion_fn, kwargs)
        except BaseException as error:  # noqa: BLE001 - carried to the caller
            box.put(("error", error))
        else:
            box.put(("ok", answer))

    threading.Thread(target=worker, daemon=True).start()
    try:
        status, payload = box.get(timeout=effective_timeout)
    except queue.Empty:
        elapsed = time.perf_counter() - start
        return ProbeResult(
            model,
            False,
            elapsed,
            _too_slow_reason(effective_timeout),
            timed_out=True,
        )
    elapsed = time.perf_counter() - start
    if status == "ok":
        if elapsed > effective_timeout:
            return ProbeResult(
                model,
                False,
                elapsed,
                _too_slow_reason(effective_timeout),
                timed_out=True,
                got_answer=True,
            )
        return ProbeResult(model, True, elapsed, got_answer=True)
    return _probe_failure(model, payload, elapsed, key, effective_timeout)


def _choice_name(choice: Any) -> str:
    return str(choice.model or choice.id or "")


def _typed_model_name(provider: str, answer: str) -> str:
    return free_models.config_model_name(provider, answer.strip())


def _short_models(provider: str, choices: tuple[Any, ...]) -> list[str]:
    if provider == "nvidia":
        result: list[str] = []
        for list_name in free_models.short_list_ids("nvidia"):
            bare = list_name.split("/", 1)[-1]
            for choice in choices:
                choice_id = str(getattr(choice, "id", "") or "")
                model = str(getattr(choice, "model", "") or "")
                if (
                    choice_id in (list_name, bare)
                    or choice_id.endswith("/" + bare)
                    or model in (list_name, bare)
                    or model.endswith("/" + list_name)
                    or model.endswith("/" + bare)
                ):
                    result.append(model or _typed_model_name(provider, list_name))
                    break
        return result
    count = free_models.OPENROUTER_SHORT_LIST_SIZE
    result = []
    for choice in choices:
        if (
            bool(getattr(choice, "free", False))
            and bool(getattr(choice, "tools", False))
            and not free_models.is_non_chat_model(choice)
        ):
            result.append(_choice_name(choice))
            if len(result) >= count:
                break
    return result
