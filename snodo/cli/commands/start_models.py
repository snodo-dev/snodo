"""The Models step of ``snodo start``: choose another model right there.

The step checks the configured models once, shows the result, and when a
needed role has no model that answers, asks which model to use for it. Models
that answered in the check come first, then the other models of the configured
providers, and a typed name is accepted too. The choice is written through
:mod:`snodo.start.models_step` with the same config edit path as
``snodo config set``, then only the changed roles are checked again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from snodo.cli.commands import start_model_access
from snodo.start import free_models, models_step

__all__ = ["handle_models", "role_label"]

_NEEDED_ORDER = ("coder", "validator", "classifier")
_TOOL_ROLES = ("coder", "validator", "recon")
_ROLE_LABELS = {
    "coder": "writes the code",
    "validator": "checks the work",
    "classifier": "sorts the work",
    "recon": "looks around the code",
}
_QUESTIONS = {
    "coder": "Model that writes the code",
    "validator": "Model that checks the work",
    "classifier": "Model that sorts the work",
}
_BOTH_CHECKING_QUESTION = "Model that checks and sorts the work"


def role_label(role: str) -> str:
    return _ROLE_LABELS.get(role, role or "model")


@dataclass(frozen=True)
class _Candidate:
    """One model offered for a role; answered ones keep their check order."""

    id: str
    model: str
    name: str
    provider: str
    tools: bool
    free: bool = False
    context_window: int = 0
    answered: bool = False
    answered_roles: tuple[str, ...] = ()


def _candidate(choice: Any, **extra: Any) -> _Candidate:
    fields: dict[str, Any] = {
        "id": str(getattr(choice, "id", "") or ""),
        "model": str(getattr(choice, "model", "") or getattr(choice, "id", "") or ""),
        "name": str(getattr(choice, "name", "") or ""),
        "provider": str(getattr(choice, "provider", "") or ""),
        "tools": bool(getattr(choice, "tools", False)),
        "free": bool(getattr(choice, "free", False)),
        "context_window": getattr(choice, "context_window", 0) or 0,
    }
    return _Candidate(**{**fields, **extra})


def _find_choice(choices: Any, model: str) -> Any | None:
    wanted = model.strip().lower()
    if not wanted:
        return None
    for choice in choices:
        values = (
            str(getattr(choice, "model", "") or "").lower(),
            str(getattr(choice, "id", "") or "").lower(),
            str(getattr(choice, "name", "") or "").lower(),
        )
        if wanted in values:
            return choice
    return None


def _supports_tools(model: str) -> bool:
    try:
        return bool(models_step._supports_tools(model))
    except Exception:
        return False


def _build_candidates(
    roles: tuple[Any, ...],
    discovered: tuple[Any, ...],
) -> list[_Candidate]:
    answered_order: list[str] = []
    answered_roles: dict[str, list[str]] = {}
    for item in roles:
        model = str(getattr(item, "model", "") or "")
        if getattr(item, "answered", None) is not True or not model:
            continue
        if model not in answered_roles:
            answered_order.append(model)
            answered_roles[model] = []
        role_name = str(getattr(item, "role", "") or "")
        if role_name and role_name not in answered_roles[model]:
            answered_roles[model].append(role_name)

    candidates: list[_Candidate] = []
    seen: set[str] = set()
    for model in answered_order:
        roles_for_model = tuple(answered_roles.get(model, ()))
        found = _find_choice(discovered, model)
        answered_tool_role = any(
            role in _TOOL_ROLES for role in roles_for_model
        )
        if found is not None:
            tools = bool(getattr(found, "tools", False)) or answered_tool_role
            choice = _candidate(
                found,
                model=model,
                answered=True,
                answered_roles=roles_for_model,
                tools=tools,
            )
        else:
            tools = answered_tool_role or _supports_tools(model)
            choice = _Candidate(
                id=model,
                model=model,
                name=model,
                provider="",
                tools=tools,
                answered=True,
                answered_roles=roles_for_model,
            )
        candidates.append(choice)
        seen.add(model.strip().lower())

    for found in discovered:
        model = str(getattr(found, "model", "") or getattr(found, "id", "") or "")
        key = model.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append(_candidate(found))
    return candidates


def _can_do_role(candidate: _Candidate, roles: tuple[str, ...]) -> bool:
    if free_models.is_non_chat_model(candidate):
        return False
    if not any(role in _TOOL_ROLES for role in roles):
        return True
    if any(role in _TOOL_ROLES for role in candidate.answered_roles):
        return True
    return bool(candidate.tools)


def _default_model(
    candidates: list[_Candidate], roles: tuple[str, ...],
) -> str | None:
    for candidate in candidates:
        if candidate.answered and _can_do_role(candidate, roles):
            return candidate.model
    return None


def _show_choices(screen: Any, choices: list[_Candidate]) -> None:
    shown = choices[: start_model_access.MODEL_PAGE_SIZE]
    for number, choice in enumerate(shown, start=1):
        name = start_model_access._choice_name(choice)
        marks: list[str] = []
        if choice.answered:
            marks.append("answered")
        if not choice.tools:
            marks.append("no tools")
        if choice.free:
            marks.append("free")
        suffix = f"  ({', '.join(marks)})" if marks else ""
        screen.print(f"    {number}. {name}{suffix}")
    remaining = len(choices) - len(shown)
    if remaining > 0:
        screen.print(
            f"    ... and {remaining} more; type part of a name to narrow the list."
        )


def _choose_replacement_model(
    screen: Any,
    choices: list[_Candidate],
    *,
    ask: Callable[[str], str],
    question: str,
    default: str | None,
) -> str | None:
    ordered = list(choices)
    visible = list(ordered)
    while True:
        if visible:
            _show_choices(screen, visible)
        else:
            screen.print("  Type a model name.")
        if default:
            answer = ask(f"{question} [{default}]: ").strip()
            if not answer:
                return default
        else:
            answer = ask(f"{question}: ").strip()
            if not answer:
                return None
        if ordered and answer.isdigit():
            index = int(answer)
            shown = visible[: start_model_access.MODEL_PAGE_SIZE]
            if 1 <= index <= len(shown):
                return start_model_access._choice_name(shown[index - 1])
            screen.print(f"Choose 1-{len(shown)}.")
            continue
        exact = start_model_access._exact_model_choice(ordered, answer)
        if exact is not None:
            return start_model_access._choice_name(exact)
        matched = start_model_access._matching_model_choices(ordered, answer)
        if matched and len(matched) < len(ordered):
            if len(matched) == 1:
                return start_model_access._choice_name(matched[0])
            visible = matched
            continue
        return answer


def _failed_needed_roles(roles: tuple[Any, ...]) -> list[str]:
    failed: list[str] = []
    for role in _NEEDED_ORDER:
        matches = [item for item in roles if str(item.role or "") == role]
        if matches and not any(item.answered is True for item in matches):
            failed.append(role)
    return failed


def _role_groups(failed: list[str]) -> list[tuple[str, ...]]:
    remaining = set(failed)
    groups: list[tuple[str, ...]] = []
    for role in _NEEDED_ORDER:
        if role not in remaining:
            continue
        if role == "validator" and "classifier" in remaining:
            groups.append(("validator", "classifier"))
            remaining.discard("validator")
            remaining.discard("classifier")
            continue
        groups.append((role,))
        remaining.discard(role)
    return groups


def _question_for(group: tuple[str, ...]) -> str:
    if len(group) > 1:
        return _BOTH_CHECKING_QUESTION
    return _QUESTIONS.get(group[0], "Model for this role")


def _print_result(screen: Any, result: Any) -> None:
    roles = tuple(result.roles or ())
    for role in roles:
        role_name = str(role.role or "")
        label = role_label(role_name)
        model = str(role.model or "")
        answered = role.answered
        sentence = str(role.sentence or "")
        if answered is True:
            screen.print(f"✓ {label}   {model}   answered")
        else:
            detail = sentence or "did not answer"
            if role_name and detail.startswith(f"{role_name} "):
                detail = label + detail[len(role_name) :]
            # The line above names the role and the model, so a known reason
            # stands on its own.
            reason = detail.removesuffix(f"{label} ({model}) did not answer.").strip()
            screen.print(f"! {label}   {model}")
            screen.print(f"    {reason or detail}")
    if not roles and result.ok:
        screen.print("  No configured models needed checking.")


def _merge_roles(
    base: tuple[Any, ...],
    changed: tuple[str, ...],
    updated: tuple[Any, ...],
) -> tuple[Any, ...]:
    kept = [item for item in base if str(item.role or "") not in changed]
    return tuple([*kept, *updated])


def _all_needed_answered(roles: tuple[Any, ...]) -> bool:
    for role in _NEEDED_ORDER:
        if not any(
            str(item.role or "") == role and item.answered is True
            for item in roles
        ):
            return False
    return True


def _check_changed_roles(changed: tuple[str, ...]) -> Any:
    try:
        return models_step.check_models(roles=changed)
    except TypeError as error:
        if "roles" not in str(error):
            raise
    from snodo.cli.commands.models_cmd import _configured_models

    wanted = set(changed)
    return models_step.check_models(
        configured_models=lambda: [
            pair for pair in _configured_models() if pair[0] in wanted
        ]
    )


def handle_models(
    screen: Any,
    *,
    ask: Callable[[str], str],
    read_secret: Callable[[str], str] | None = None,
) -> None:
    """Show the model check and let the person replace a model that failed."""
    findings = models_step.config_findings()
    if findings:
        screen.print(models_step.invalid_config_sentence(findings))
        return
    try:
        checked = models_step.check_models()
    except Exception as error:
        screen.print(f"The model check could not run: {error}")
        return
    _print_result(screen, checked)
    roles = tuple(checked.roles or ())

    while True:
        failed = _failed_needed_roles(roles)
        if not failed:
            return
        if not any(item.answered is True for item in roles):
            screen.print("  No model answered. Set up model access again.")
            try:
                start_model_access.handle_model_access(
                    screen, ask=ask, read_secret=read_secret or ask,
                )
            except KeyboardInterrupt:
                screen.print("No model was changed.")
                return
            try:
                checked = models_step.check_models()
            except Exception as error:
                screen.print(f"The model check could not run: {error}")
                return
            _print_result(screen, checked)
            roles = tuple(checked.roles or ())
            if not any(item.answered is True for item in roles):
                return
            continue

        with start_model_access._quiet_catalog_log():
            discovered = models_step.configured_model_choices()
        candidates = _build_candidates(roles, discovered)
        planned: dict[str, str] = {}
        try:
            for group in _role_groups(failed):
                default = _default_model(candidates, group)
                model = _choose_replacement_model(
                    screen,
                    candidates,
                    ask=ask,
                    question=_question_for(group),
                    default=default,
                )
                if model is None:
                    screen.print("No model was changed.")
                    return
                for role in group:
                    planned[role] = model
        except KeyboardInterrupt:
            screen.print("No model was changed.")
            return

        try:
            update = models_step.set_role_models(planned)
        except Exception as error:
            screen.print(f"The chosen models could not be saved: {error}")
            return
        if not update.ok:
            message = update.message or "The chosen models could not be saved."
            screen.print(message)
            return
        for role, old, new in update.changes:
            screen.print(f"✓ {role_label(role)}   {old} -> {new}")
        config_line = f"  Config: {update.config_path}"
        print_raw = getattr(screen, "print_raw", None)
        if callable(print_raw):
            print_raw(config_line)
        else:
            screen.print(config_line)

        changed = tuple(planned.keys())
        try:
            updated = _check_changed_roles(changed)
        except Exception as error:
            screen.print(f"The model check could not run: {error}")
            return
        _print_result(screen, updated)
        roles = _merge_roles(roles, changed, tuple(updated.roles or ()))
        changed_failed = [
            role
            for role in changed
            if not any(
                str(item.role or "") == role and item.answered is True
                for item in (updated.roles or ())
            )
        ]
        if not changed_failed and updated.ok:
            if _all_needed_answered(roles):
                models_step.remember_models_check()
            return
