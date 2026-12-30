"""The first getting-started step: free models or another own key.

The screen only asks and shows. Provider addresses, limits and the short lists
live in :mod:`snodo.start.free_models`; storing keys and role models uses the
own-key code in :mod:`snodo.start.models_step`. No function here prints a key
or puts one in a result or an error line.
"""

from __future__ import annotations

import logging
import time as time
from contextlib import contextmanager
from typing import Any, Callable

from snodo.start import free_models, models_step
from snodo.start.model_probe import (
    _DEFAULT_PROBE_TIMEOUT as _DEFAULT_PROBE_TIMEOUT,
    PROBE_TIMEOUT_SECONDS as PROBE_TIMEOUT_SECONDS,
    ProbeResult,
    _choice_name,
    _hide_key,
    _probe_timeout,
    _seconds_text,
    _short_models,
    _typed_model_name,
    probe_model,
)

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


# ---------------------------------------------------------------------------
# Model choices and the own-key way
# ---------------------------------------------------------------------------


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
