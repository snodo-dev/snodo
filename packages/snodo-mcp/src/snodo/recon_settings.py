"""Shared resolution and validation for recon configuration settings."""

import inspect


def resolve_recon_settings(config):
    """Return configured recon budgets, validating the deadline consistently."""
    from snodo.recon import (
        RECON_DEFAULT_DEADLINE_SECONDS, RECON_DEFAULT_MAX_TOKENS,
        RECON_DEFAULT_MAX_TOOL_TURNS,
    )

    recon = config.get("llm", {}).get("recon", {})
    deadline = recon.get("deadline_seconds", RECON_DEFAULT_DEADLINE_SECONDS)
    if isinstance(deadline, bool):
        raise ValueError("llm.recon.deadline_seconds must be a positive integer")
    try:
        deadline = int(deadline)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("llm.recon.deadline_seconds must be a positive integer") from exc
    if deadline <= 0:
        raise ValueError("llm.recon.deadline_seconds must be a positive integer")
    return {
        "max_tool_turns": recon.get("max_tool_turns", RECON_DEFAULT_MAX_TOOL_TURNS),
        "max_tokens": recon.get("max_tokens", RECON_DEFAULT_MAX_TOKENS),
        "deadline_seconds": deadline,
        "reasoning_effort": recon.get("reasoning_effort"),
    }


def optional_reasoning_effort_kwargs(function, reasoning_effort):
    """Return the optional effort keyword only for callables that accept it.

    Recon call seams are replaceable in tests and by embedders.  Older
    stand-ins have the original seven positional arguments and no keyword
    arguments, so an unset or unsupported optional keyword must not be forced
    on them.
    """
    if reasoning_effort is None:
        return {}
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return {}
    for parameter in parameters:
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            return {"reasoning_effort": reasoning_effort}
        if parameter.name == "reasoning_effort" and parameter.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return {"reasoning_effort": reasoning_effort}
    return {}


def recon_run_kwargs(function, reasoning_effort, max_tool_turns, max_tokens, deadline_seconds):
    """Build worker arguments without forcing effort onto legacy callables."""
    return {
        "max_tool_turns": max_tool_turns,
        "max_tokens": max_tokens,
        "deadline_seconds": deadline_seconds,
        **optional_reasoning_effort_kwargs(function, reasoning_effort),
    }


def call_with_reasoning_effort(function, reasoning_effort, *args, observer=None, **kwargs):
    """Call a recon seam with effort only when the seam accepts it."""
    if observer is not None:
        kwargs["observer"] = observer
    kwargs.update(optional_reasoning_effort_kwargs(function, reasoning_effort))
    return function(*args, **kwargs)


def recon_call_kwargs(function, reasoning_effort, observer=None):
    """Build manager-chain arguments with the legacy observer filtering."""
    parameters = inspect.signature(function).parameters
    kwargs = {"observer": observer} if "observer" in parameters else {}
    kwargs.update(optional_reasoning_effort_kwargs(function, reasoning_effort))
    return kwargs
