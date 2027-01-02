"""Best-effort Jev selection for coder models."""

import sys
from pathlib import Path


def resolve_coder_model_with_source(command_line_model, protocol, config_manager, mode=None):
    """Resolve the run's coder model and its origin."""
    if command_line_model is not None:
        return command_line_model, "cli"

    if protocol is not None:
        starting_mode = mode if mode is not None else getattr(protocol, "initial_mode", None)
        get_mode = getattr(protocol, "get_mode", None)
        mode_config = {}
        if starting_mode and callable(get_mode):
            try:
                mode_obj = get_mode(starting_mode)
            except (KeyError, LookupError, ValueError):
                mode_obj = None
            mode_config = getattr(mode_obj, "coder_config", None) or {}
        pinned_model = mode_config.get("model") if isinstance(mode_config, dict) else None
        if pinned_model:
            return pinned_model, "pinned"

    default = config_manager.get_coder_model()
    try:
        from snodo.infrastructure.config import load_llm_config
        fallback = load_llm_config().coder.fallback
        return _available_default(default, fallback), "default"
    except Exception:
        return default, "default"


def resolve_coder_model(command_line_model, protocol, config_manager, mode=None):
    """Resolve the run's coder model: CLI override, mode pin, then user default."""
    return resolve_coder_model_with_source(command_line_model, protocol, config_manager, mode)[0]


def format_coder_model_log_line(model, source):
    """Format a plan task's coder model and resolution source."""
    return f"coder model: {model} (source: {source})"


def _available_default(default, fallback, resting=None, progress=None):
    from snodo.infrastructure.coder_rest import resting_models

    resting = resting if resting is not None else resting_models()
    if default not in resting:
        return default
    available = next((model for model in fallback if model not in resting), None)
    if available is None:
        return default
    _report_rest(default, resting[default], progress)
    return available


def _report_rest(model, until, progress):
    (progress or print)(f"coder model {model} resting until {until.isoformat()}; leaving it out")


def select_coder_model(
    project_root, task_text, candidates_config, default_model, explicit_model=None, progress=None
):
    """Return the explicit, selected, or configured coder model."""
    return select_coder_model_with_source(
        project_root, task_text, candidates_config, default_model, explicit_model, progress
    )[0]


def select_coder_model_with_source(
    project_root, task_text, candidates_config, default_model, explicit_model=None, progress=None
):
    """Return the selected coder model and whether Jev selected it."""
    if explicit_model is not None:
        return explicit_model, "default"
    from snodo.infrastructure.coder_rest import resting_models

    resting = resting_models()
    fallback = getattr(candidates_config, "fallback", None) or []
    original_default = default_model
    try:
        from snodo.model_selection_config import resolve_model_selection

        selection, _reason = resolve_model_selection(Path(project_root))
    except Exception:
        return _available_default(default_model, fallback, resting, progress), "default"
    if not selection or selection.selector != "jev" or "coder" not in selection.applied_to:
        return _available_default(default_model, fallback, resting, progress), "default"
    try:
        candidates = list(dict.fromkeys(candidates_config.model_names()))
    except Exception:
        return _available_default(default_model, fallback, resting, progress), "default"
    if len(candidates) < 2 and not any(model in resting for model in candidates):
        return default_model, "default"
    available = [model for model in candidates if model not in resting]
    if available:
        for model in candidates:
            if model in resting:
                _report_rest(model, resting[model], progress)
        if default_model in resting and default_model not in candidates:
            _report_rest(default_model, resting[default_model], progress)
        candidates = available
        if default_model in resting:
            default_model = available[0]
    else:
        return original_default, "default"
    if len(candidates) < 2:
        return (candidates[0] if candidates else default_model), "default"
    try:
        notes = candidates_config.model_notes()
    except Exception:
        notes = {}
    try:
        from snodo.infrastructure.model_catalog import describe
    except Exception:
        describe = None
    descriptions = {}
    for model in candidates:
        try:
            descriptions[model] = notes.get(model) or (describe(model) if describe else None)
        except Exception:
            descriptions[model] = notes.get(model)
    try:
        from snodo.infrastructure.inflight_load import count_inflight_by_model
        from snodo.infrastructure.model_evidence import add_load_hint

        counts = count_inflight_by_model(project_root, candidates)
        if counts is not None:
            descriptions = add_load_hint(descriptions, counts)
    except Exception:  # noqa: S110 — load hint is best-effort
        pass
    try:
        from snodo_validator_tool_jev.selector import choose_model

        options = {"descriptions": descriptions}
        selection_model = getattr(selection, "model", None)
        if selection_model:
            options["provider_model"] = selection_model
        choice = choose_model(candidates, selection.objective, task_text, **options)
        if choice.decided_by != "default" and choice.model in candidates:
            chosen = choice.model
            source = "jev"
            if progress:
                probability_suffix = (
                    f", p={choice.probability:.2f}"
                    if getattr(choice, "probability", None) is not None
                    else ""
                )
                probabilities = getattr(choice, "probabilities", None)
                runner_up_suffix = ""
                if isinstance(probabilities, dict):
                    ranked = sorted(probabilities.items(), key=lambda item: item[1], reverse=True)
                    runner_up = next((item for item in ranked if item[0] != chosen), None)
                    if runner_up is not None:
                        runner_up_suffix = f", runner_up={runner_up[0]} (p={runner_up[1]:.2f})"
                progress(
                    f"model selected {chosen} (decided_by=jev{probability_suffix}{runner_up_suffix})"
                )
        else:
            chosen = default_model
            source = "default"
            _warn_fallback()
    except Exception:
        choice = None
        chosen = default_model
        source = "default"
        _warn_fallback()
    if getattr(selection, "scorer", "off") == "shadow":
        try:
            from snodo.infrastructure.coder_model_shadow import (
                read_coder_history,
                record_coder_shadow,
            )

            history = read_coder_history(project_root, candidates)
            record_coder_shadow(
                project_root,
                "coder",
                selection.objective,
                candidates,
                getattr(choice, "model", None),
                getattr(choice, "decided_by", "default"),
                getattr(choice, "probability", None),
                history,
                getattr(choice, "probabilities", None),
                getattr(choice, "confidence", None),
                len(task_text),
            )
        except Exception:  # noqa: S110 — shadow work is best-effort
            pass
    return chosen, source


def _warn_fallback():
    print(
        "\033[33mWarning: Jev model selection could not decide; using the configured coder model.\033[0m",
        file=sys.stderr,
    )
