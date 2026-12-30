"""The first getting-started step: free models or another own key.

The screen only asks and shows. Provider addresses, limits and the short lists
live in :mod:`snodo.start.free_models`; storing keys and role models uses the
own-key code in :mod:`snodo.start.models_step`. No function here prints a key
or puts one in a result or an error line.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable

from snodo.start import free_models, models_step

__all__ = [
    "MODEL_BOTH_NOTE",
    "MODEL_PAGE_SIZE",
    "SHARED_ROLES_LINE",
    "TURN_LIMIT_LINE",
    "ProbeResult",
    "handle_model_access",
    "probe_model",
]

MODEL_PAGE_SIZE = 10
MODEL_BOTH_NOTE = "One model for both works; a second model for the checks finds more."
TURN_LIMIT_LINE = "Coder turn limit set to 30."
SHARED_ROLES_LINE = (
    "The model that checks the work also sorts the work and looks around the code."
)

_DEFAULT_PROBE_TIMEOUT = free_models.PROBE_TIMEOUT_SECONDS
PROBE_TIMEOUT_SECONDS = _DEFAULT_PROBE_TIMEOUT


class _CatalogWarningFilter(logging.Filter):
    """Keep warnings about model lists that cannot be fetched off the screen."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        return "models.dev" not in message and "model discovery failed" not in message


@contextmanager
def _quiet_catalog_log():
    """Hide warnings about model lists while the guide asks for a model."""
    loggers = [
        logging.getLogger("snodo.infrastructure.model_catalog"),
        logging.getLogger("snodo.infrastructure.model_discovery"),
    ]
    catalog_filter = _CatalogWarningFilter()
    for logger in loggers:
        logger.addFilter(catalog_filter)
    try:
        yield
    finally:
        for logger in loggers:
            logger.removeFilter(catalog_filter)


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


# ---------------------------------------------------------------------------
# Model choices and the own-key way
# ---------------------------------------------------------------------------


def _choice_name(choice: Any) -> str:
    return str(choice.model or choice.id or "")


def _choice_field_values(choice: Any) -> tuple[str, str, str]:
    return (
        str(choice.model or "").lower(),
        str(choice.id or "").lower(),
        str(choice.name or "").lower(),
    )


def _choice_sort_key(choice: Any) -> tuple[bool, str]:
    return (not bool(choice.tools), _choice_name(choice).lower())


def _choice_marks(choice: Any) -> str:
    marks = [] if getattr(choice, "tools", False) else ["no tools"]
    if getattr(choice, "free", False):
        marks.append("free")
    return f"  ({', '.join(marks)})" if marks else ""


def _show_model_choices(
    screen: Any, choices: list[Any], *, limit: int = MODEL_PAGE_SIZE,
) -> None:
    for number, choice in enumerate(choices[:limit], start=1):
        screen.print(f"    {number}. {_choice_name(choice)}{_choice_marks(choice)}")
    remaining = len(choices) - limit
    if remaining > 0:
        screen.print(
            f"    ... and {remaining} more; type part of a name to narrow the list."
        )


def _exact_model_choice(choices: list[Any], answer: str) -> Any | None:
    wanted = answer.strip().lower()
    if not wanted:
        return None
    for index in range(3):
        for choice in choices:
            if _choice_field_values(choice)[index] == wanted:
                return choice
    return None


def _matching_model_choices(choices: list[Any], query: str) -> list[Any]:
    wanted = query.strip().lower()
    if not wanted:
        return []
    return [
        choice
        for choice in choices
        if any(wanted in value for value in _choice_field_values(choice))
    ]


def _show_offerable_choices(screen: Any, choices: tuple[Any, ...]) -> list[Any]:
    offerable = [choice for choice in choices if free_models.is_offerable_model(choice)]
    left_out = len(choices) - len(offerable)
    if left_out:
        plural = "s" if left_out != 1 else ""
        screen.print(
            f"  {left_out} model{plural} left out (unknown context size or under "
            f"{free_models.MIN_CONTEXT_WINDOW:,} tokens)."
        )
    ordered = sorted(offerable, key=_choice_sort_key)
    if ordered:
        _show_model_choices(screen, ordered)
    return ordered


def _choose_model(
    screen: Any,
    choices: tuple[Any, ...],
    *,
    ask: Callable[[str], str],
    question: str,
    default: str | None = None,
    typed_ok: bool = False,
) -> str | None:
    ordered = sorted(choices, key=_choice_sort_key)
    visible = list(ordered)
    empty_answers = 0
    while True:
        if visible:
            _show_model_choices(screen, visible)
        elif typed_ok:
            screen.print("  Type a model name for this provider.")
        if default:
            answer = ask(f"{question} [{default}]: ").strip()
            if not answer:
                return default
        else:
            answer = ask(f"{question}: ").strip()
            if not answer:
                empty_answers += 1
                if empty_answers >= 2:
                    return None
                screen.print("Type a number or a model name.")
                continue
        if ordered and answer.isdigit():
            index = int(answer)
            shown = visible[:MODEL_PAGE_SIZE]
            if 1 <= index <= len(shown):
                return _choice_name(shown[index - 1])
            screen.print(f"Choose 1-{len(shown)}.")
            continue
        if not ordered:
            if typed_ok:
                return answer
            screen.print("No model list is available; type a model name.")
            continue
        exact = _exact_model_choice(ordered, answer)
        if exact is not None:
            return _choice_name(exact)
        matched = _matching_model_choices(ordered, answer)
        if matched:
            visible = matched
            continue
        screen.print(
            f"No model contains {answer}. Type a number, a full name, or part of a name."
        )


def _choose_provider(screen: Any, ask: Callable[[str], str]) -> str:
    try:
        names = list(models_step.provider_choices())
    except Exception:
        names = []
    if not names:
        names = list(models_step.OFFERED_PROVIDERS)
    if not names:
        return ""
    screen.print("  Providers:")
    for number, name in enumerate(names, start=1):
        screen.print(f"    {number}. {name}")
    while True:
        answer = ask("Provider [1]: ").strip()
        if not answer:
            return names[0]
        if answer in names:
            return answer
        if answer.isdigit():
            index = int(answer)
            if 1 <= index <= len(names):
                return names[index - 1]
        screen.print(f"Choose 1-{len(names)}.")


def _choose_role_models(
    screen: Any, choices: tuple[Any, ...], *, ask: Callable[[str], str],
) -> tuple[str, str] | None:
    screen.print(f"  {MODEL_BOTH_NOTE}")
    coder = _choose_model(
        screen, choices, ask=ask, question="Model that writes the code", typed_ok=True,
    )
    if coder is None:
        return None
    validator = _choose_model(
        screen,
        choices,
        ask=ask,
        question="Model that checks the work",
        default=coder,
        typed_ok=True,
    )
    if validator is None:
        return None
    return coder, validator


def own_key_flow(screen: Any, *, ask: Callable[[str], str], read_secret: Callable[[str], str]) -> str | bool:
    provider = _choose_provider(screen, ask)
    if not provider:
        screen.print("No provider is available to choose from.")
        return False
    key = read_secret(f"API key for {provider}: ")
    if not key.strip():
        return "back"
    key = key.strip()
    try:
        result = models_step.use_own_key(provider, key)
    except Exception as error:
        screen.print(f"The key could not be stored: {_hide_key(error, key)}")
        return False
    if not result.ok:
        message = result.message or "The key could not be stored."
        screen.print(_hide_key(message, key))
        return False

    turn_set = bool(result.max_tool_turns_set)
    announced_turn = TURN_LIMIT_LINE in str(result.message or "")
    choices = tuple(result.models or ())
    if not choices:
        message = str(result.message or "")
        if message:
            screen.print(_hide_key(message, key))
    chosen = _choose_role_models(screen, choices, ask=ask)
    if chosen is None:
        return "back"
    coder, validator = chosen
    try:
        applied = models_step.use_own_key(
            provider, key, coder_model=coder, validator_model=validator,
        )
    except Exception as error:
        screen.print(f"The chosen models could not be saved: {_hide_key(error, key)}")
        return False
    if not applied.ok:
        message = applied.message
        if message:
            screen.print(_hide_key(message, key))
        return False
    turn_set = turn_set or bool(applied.max_tool_turns_set)
    applied_message = str(applied.message or "")
    if turn_set and not (announced_turn or TURN_LIMIT_LINE in applied_message):
        screen.print(TURN_LIMIT_LINE)
    screen.print(SHARED_ROLES_LINE)
    return True


# ---------------------------------------------------------------------------
# Free-model way
# ---------------------------------------------------------------------------


def _choose_free_provider(screen: Any, ask: Callable[[str], str]) -> str:
    names = free_models.provider_names()
    screen.print("  Providers:")
    for number, name in enumerate(names, start=1):
        entry = free_models.get_provider(name)
        screen.print(f"    {number}. {entry.label if entry else name}")
    while True:
        answer = ask("Provider [1]: ").strip()
        if not answer:
            return names[0]
        lower = answer.lower()
        for name in names:
            entry = free_models.get_provider(name)
            if lower in (name, (entry.label if entry else name).lower()):
                return name
        if answer.isdigit():
            index = int(answer)
            if 1 <= index <= len(names):
                return names[index - 1]
        screen.print(f"Choose 1-{len(names)}.")


def _typed_model_name(provider: str, answer: str) -> str:
    return free_models.config_model_name(provider, answer.strip())


def _choose_free_model(
    screen: Any,
    choices: tuple[Any, ...],
    *,
    provider: str,
    ask: Callable[[str], str],
    question: str,
    default: str | None = None,
    show_left_out: bool = True,
) -> str | None:
    if show_left_out:
        ordered = _show_offerable_choices(screen, choices)
        if not ordered and choices:
            short_names = _short_models(provider, choices)
            if short_names:
                ordered = [
                    models_step.ModelChoice(
                        id=name,
                        model=name,
                        name=name,
                        provider=provider,
                        tools=True,
                    )
                    for name in short_names
                ]
                _show_model_choices(screen, ordered)
                if default is None:
                    default = short_names[0]
            else:
                screen.print(f"  For example: {_choice_name(choices[0])}")
    else:
        ordered = sorted(choices, key=_choice_sort_key)
        if ordered:
            _show_model_choices(screen, ordered)
    visible = list(ordered)
    empty_answers = 0
    while True:
        if default:
            answer = ask(f"{question} [{default}]: ").strip()
            if not answer:
                return default
        else:
            answer = ask(f"{question}: ").strip()
            if not answer:
                empty_answers += 1
                if empty_answers >= 2:
                    return None
                if visible:
                    screen.print("Type a number or a model name.")
                else:
                    screen.print("Type a model name for this provider.")
                continue
        if ordered and answer.isdigit():
            index = int(answer)
            shown = visible[:MODEL_PAGE_SIZE]
            if 1 <= index <= len(shown):
                return _choice_name(shown[index - 1])
            screen.print(f"Choose 1-{len(shown)}.")
            continue
        exact = _exact_model_choice(ordered, answer)
        if exact is not None:
            return _choice_name(exact)
        matched = _matching_model_choices(ordered, answer)
        if matched and len(matched) < len(ordered):
            visible = matched
            _show_model_choices(screen, visible)
            continue
        return _typed_model_name(provider, answer)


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


def _save_free_model(
    screen: Any,
    provider: str,
    key: str,
    model: str,
    *,
    turn_limit_set: bool = False,
) -> bool:
    try:
        result = models_step.use_own_key(
            provider, key, coder_model=model, validator_model=model,
        )
    except Exception as error:
        screen.print(f"The chosen models could not be saved: {_hide_key(error, key)}")
        return False
    if not result.ok:
        message = result.message or "The chosen models could not be saved."
        screen.print(_hide_key(message, key))
        return False
    message = str(result.message or "")
    if (
        turn_limit_set or result.max_tool_turns_set
    ) and TURN_LIMIT_LINE not in message:
        screen.print(TURN_LIMIT_LINE)
    screen.print(SHARED_ROLES_LINE)
    return True


def _refusal_sentence(provider: str) -> str:
    entry = free_models.get_provider(provider)
    if entry is not None and entry.key_url:
        return (
            "The provider refused the key; get another key at "
            f"{entry.key_url}."
        )
    return "The provider refused the key; get another key."


def _failure_choice(
    screen: Any,
    provider: str,
    choices: tuple[Any, ...],
    fastest: str | None,
    *,
    ask: Callable[[str], str],
    refused: bool = False,
) -> tuple[str, Any] | str:
    other = "openrouter" if provider == "nvidia" else "nvidia"
    other_entry = free_models.get_provider(other)
    other_label = other_entry.label if other_entry else other
    if refused:
        screen.print("  1. Use another API key")
        screen.print(f"  2. Use {other_label} instead (the other provider)")
        while True:
            answer = ask("Choose [1]: ").strip()
            lower = answer.lower()
            if not answer or lower in (
                "1",
                "key",
                "another key",
                "another api key",
                "api key",
            ):
                return "another_key"
            if (
                lower in ("2", "other", "other provider", other, other_label.lower())
                or (other in lower and "use" in lower)
            ):
                return ("switch", other)
            screen.print("Choose 1-2.")
    while True:
        screen.print("  1. Choose another model")
        screen.print(f"  2. Use {other_label} instead (the other provider)")
        screen.print("  3. Use another API key")
        if fastest:
            prompt = f"Choose [Enter uses {fastest}]: "
        else:
            prompt = "Choose [1]: "
        answer = ask(prompt).strip()
        lower = answer.lower()
        if not answer:
            if fastest:
                return ("model", fastest)
            model = _choose_free_model(
                screen,
                choices,
                provider=provider,
                ask=ask,
                question="Model for all roles",
            )
            if model is None:
                continue
            return ("model", model)
        if lower in ("1", "model", "another model", "choose another model"):
            model = _choose_free_model(
                screen,
                choices,
                provider=provider,
                ask=ask,
                question="Model for all roles",
            )
            if model is None:
                continue
            return ("model", model)
        if (
            lower in ("2", "other", "other provider", other, other_label.lower())
            or (other in lower and "use" in lower)
        ):
            return ("switch", other)
        if lower in ("3", "key", "another key", "another api key", "api key"):
            return "another_key"
        if answer.isdigit():
            screen.print("Choose 1-3.")
            continue
        return ("model", _typed_model_name(provider, answer))


def _probe_and_choose(
    screen: Any,
    provider: str,
    key: str,
    choices: tuple[Any, ...],
    candidates: list[str],
    *,
    ask: Callable[[str], str],
    on_refused: Callable[[], None] | None = None,
) -> tuple[str, Any] | str:
    attempts: list[ProbeResult] = []
    chosen: ProbeResult | None = None
    refused = False
    for model in candidates:
        screen.print(f"  Trying {model}...")
        result = probe_model(model, key=key)
        attempts.append(result)
        if result.answered:
            screen.print(
                f"  {model} answered in {_seconds_text(result.seconds)} seconds."
            )
            chosen = result
            break
        screen.print(f"  {model}: {result.reason}")
        if result.refused_key:
            refused = True
            if on_refused is not None:
                on_refused()
            break
    if chosen is not None:
        model = _choose_free_model(
            screen,
            choices,
            provider=provider,
            ask=ask,
            question="Model for all roles",
            default=chosen.model,
            show_left_out=bool(choices),
        )
        if model is None:
            return "back"
        return ("model", model)

    timeout = _probe_timeout()
    if any(item.timed_out for item in attempts):
        screen.print(
            f"  No model answered within {_seconds_text(timeout)} seconds."
        )
    if refused:
        screen.print(f"  {_refusal_sentence(provider)}")
        return _failure_choice(
            screen, provider, choices, None, ask=ask, refused=True,
        )
    slow = [
        item for item in attempts
        if item.got_answer and item.seconds is not None
    ]
    fastest = min(slow, key=lambda item: item.seconds or 0.0) if slow else None
    if fastest is not None:
        screen.print(
            f"  The fastest model that answered was {fastest.model} in "
            f"{_seconds_text(fastest.seconds)} seconds."
        )
    return _failure_choice(
        screen, provider, choices, fastest.model if fastest else None, ask=ask,
    )


_KEY_FIELDS = ("api_key", "api_key_ref", "api_key_env")


def _key_snapshot(provider: str) -> dict[str, Any]:
    """Return the provider's key fields as they were before this step."""
    try:
        from snodo.config import ConfigManager

        config = ConfigManager().load()
    except Exception:
        return {}
    providers = config.get("providers") if isinstance(config, dict) else None
    entry = providers.get(provider) if isinstance(providers, dict) else None
    if not isinstance(entry, dict):
        return {}
    return {
        field: entry[field] for field in _KEY_FIELDS if field in entry
    }


def _restore_key(provider: str, snapshot: dict[str, Any]) -> None:
    """Put a provider's key fields back after a refused key is left behind."""
    try:
        from snodo.config import ConfigManager

        manager = ConfigManager()
        manager.remove_key(provider)
        for field in _KEY_FIELDS:
            if field in snapshot:
                manager.set_value(("providers", provider, field), snapshot[field])
        if "api_key_env" not in snapshot:
            manager.remove_value(("providers", provider, "api_key_env"))
        providers = manager.load().get("providers")
        entry = providers.get(provider) if isinstance(providers, dict) else None
        if isinstance(entry, dict) and not entry:
            manager.remove_value(("providers", provider))
    except Exception:
        return


def free_models_flow(
    screen: Any,
    *,
    ask: Callable[[str], str],
    read_secret: Callable[[str], str],
    provider: str | None = None,
) -> str | bool:
    with _quiet_catalog_log():
        if provider is None:
            provider = _choose_free_provider(screen, ask)
        snapshots: dict[str, dict[str, Any]] = {}
        refused: set[str] = set()
        working: set[str] = set()
        try:
            while True:
                entry = free_models.get_provider(provider)
                if entry is None:
                    screen.print("No free provider is available to choose from.")
                    return False
                name = entry.name
                screen.print(f"  {entry.label}")
                screen.print(f"  Get a free key at {entry.key_url}")
                screen.print(f"  {entry.limits}")
                key = read_secret(f"API key for {name}: ")
                if not isinstance(key, str) or not key.strip():
                    return "back"
                key = key.strip()
                if name not in snapshots:
                    snapshots[name] = _key_snapshot(name)
                try:
                    stored = models_step.use_own_key(name, key)
                except Exception as error:
                    screen.print(
                        f"The key could not be stored: {_hide_key(error, key)}"
                    )
                    return False
                if not stored.ok:
                    message = stored.message or "The key could not be stored."
                    screen.print(_hide_key(message, key))
                    return False
                initial_turn_set = bool(stored.max_tool_turns_set)

                choices = tuple(stored.listed_models or stored.models or ())
                if not choices:
                    screen.print(f"  The {entry.label} model list could not be read.")
                    if entry.short_list:
                        candidates: list[str] | None = [
                            free_models.fallback_model(name) or ""
                        ]
                        choices = ()
                    else:
                        model = _choose_free_model(
                            screen,
                            (),
                            provider=name,
                            ask=ask,
                            question="Model for all roles",
                            show_left_out=False,
                        )
                        if model is None:
                            return "back"
                        if _save_free_model(
                            screen, name, key, model,
                            turn_limit_set=initial_turn_set,
                        ):
                            working.add(name)
                            return True
                        return False
                else:
                    candidates = _short_models(name, choices)
                    if not candidates:
                        candidates = []

                outcome = _probe_and_choose(
                    screen,
                    name,
                    key,
                    choices,
                    list(candidates or ()),
                    ask=ask,
                    on_refused=lambda name=name: refused.add(name),
                )
                if isinstance(outcome, tuple):
                    kind, value = outcome
                    if kind == "model":
                        if _save_free_model(
                            screen, name, key, str(value),
                            turn_limit_set=initial_turn_set,
                        ):
                            working.add(name)
                            return True
                        return False
                    if kind == "switch":
                        provider = str(value)
                        continue
                if outcome == "another_key":
                    continue
                if outcome == "back":
                    return "back"
                return False
        finally:
            for name in list(refused):
                if name not in working and name in snapshots:
                    _restore_key(name, snapshots[name])


def handle_model_access(
    screen: Any,
    *,
    ask: Callable[[str], str],
    read_secret: Callable[[str], str],
) -> None:
    """Ask how models get access, then run the chosen way to the end."""
    with _quiet_catalog_log():
        while True:
            screen.print(f"  1. {free_models.FREE_MODELS_CHOICE}")
            screen.print(f"  2. {free_models.OTHER_PROVIDER_CHOICE}")
            answer = ask("Choose [1]: ").strip()
            if answer in ("", "1"):
                outcome = free_models_flow(
                    screen, ask=ask, read_secret=read_secret,
                )
                if outcome == "back":
                    screen.print()
                    continue
                return
            if answer == "2":
                outcome = own_key_flow(screen, ask=ask, read_secret=read_secret)
                if outcome == "back":
                    screen.print()
                    continue
                return
            screen.print("Choose 1 or 2.")
