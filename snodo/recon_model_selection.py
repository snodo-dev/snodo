"""Shared Jev selection and shadow scoring policy for recon entry points."""
from pathlib import Path
import sys


def select_recon_model(project_root, query, lanes, explicit_agents=False, recon_pool=None):
    """Apply protocol Jev policy to eligible recon; return selection metadata."""
    metadata = {"selection": None, "choice": None, "candidates": []}
    fanout = len(lanes) > 1 and all(len(lane) == 1 for lane in lanes)
    if explicit_agents or (not fanout and (len(lanes) != 1 or len(lanes[0]) <= 1)):
        return metadata
    try:
        from snodo.model_selection_config import resolve_model_selection
        selection, reason = resolve_model_selection(Path(project_root))
        if reason:
            print(f"\033[33mWarning: invalid model_selection in user config: {reason}; using the configured recon model order.\033[0m", file=sys.stderr)
    except Exception:
        selection = None
    if not selection or selection.selector != "jev" or "recon" not in selection.applied_to:
        return metadata
    if fanout:
        if recon_pool is None:
            try:
                from snodo.config import ConfigManager
                recon_pool = ConfigManager().load().get("llm", {}).get("recon", {}).get("models", [])
                recon_pool = [item.get("model") if isinstance(item, dict) else item for item in recon_pool]
            except Exception:
                recon_pool = []
        candidates = [m for m in recon_pool if isinstance(m, str) and "luna" not in m.lower()]
        lane_count = len(lanes)
    else:
        candidates = [m for m in lanes[0] if "luna" not in m.lower()]
        lane_count = 1
    metadata.update(selection=selection, candidates=candidates)
    if len(candidates) <= 1:
        return metadata
    try:
        from snodo_validator_tool_jev.selector import choose_model
        from snodo.infrastructure.config import ReconConfig
        from snodo.config import ConfigManager

        recon_config = ReconConfig.model_validate(
            ConfigManager().load().get("llm", {}).get("recon", {})
        )
        configured_candidates = recon_config.model_names()
        notes = recon_config.model_notes()
        try:
            from snodo.infrastructure.model_catalog import describe
        except Exception:
            describe = None
        descriptions = {}
        for model in candidates:
            if model not in configured_candidates:
                continue
            try:
                description = notes.get(model) or (describe(model) if describe else None)
            except Exception:
                description = None
            if description:
                descriptions[model] = description
        try:
            from snodo.infrastructure.inflight_load import count_inflight_by_model
            from snodo.infrastructure.model_evidence import add_load_hint

            descriptions = add_load_hint(
                descriptions,
                count_inflight_by_model(project_root, candidates),
            )
        except Exception:
            descriptions = dict(descriptions)
        options = {"descriptions": descriptions}
        selection_model = getattr(selection, "model", None)
        if selection_model:
            options["provider_model"] = selection_model
        choice = choose_model(candidates, selection.objective, query, **options)
    except ImportError:
        print("\033[33mWarning: Jev model chooser is unavailable; using the first configured recon model.\033[0m", file=sys.stderr)
        return metadata
    metadata["choice"] = choice
    probabilities = getattr(choice, "probabilities", None)
    if fanout:
        ranked = sorted(
            (model for model in candidates if isinstance(probabilities, dict) and model in probabilities),
            key=lambda model: probabilities[model], reverse=True,
        )
        if choice.decided_by == "default" or len(ranked) < lane_count:
            print("\033[33mWarning: Jev model selection could not rank the recon fan-out; using the configured recon model order.\033[0m", file=sys.stderr)
        else:
            from snodo.recon_model_diversity import pick_diverse_models

            chosen = pick_diverse_models(ranked, lane_count)
            lanes[:] = [[model] for model in chosen]
            metadata.update(fanout_ranked=True, chosen_models=chosen)
            if len(chosen) < lane_count:
                print(
                    f"\033[33mWarning: only {len(chosen)} distinct recon models were available; "
                    f"running {len(chosen)} fan-out lanes.\033[0m",
                    file=sys.stderr,
                )
    elif choice.decided_by == "default":
        print("\033[33mWarning: Jev model selection used its default; using the first configured recon model.\033[0m", file=sys.stderr)
    elif choice.model in lanes[0]:
        lanes[0] = [choice.model] + [m for m in lanes[0] if m != choice.model]
    return metadata


def record_recon_shadow(project_root, recon_id, metadata):
    """Best-effort append of scorer comparison; never affects a recon run."""
    selection, choice, candidates = (metadata.get(k) for k in ("selection", "choice", "candidates"))
    if not selection or getattr(selection, "scorer", "off") != "shadow" or choice is None:
        return
    try:
        from datetime import datetime, timezone
        from snodo.infrastructure.model_history import get_model_history
        from snodo.infrastructure.model_scorer import score_models
        from snodo.infrastructure.model_selection_shadow import append_record
        scored = score_models(get_model_history(project_root, activity="recon", models=candidates), candidates, selection.objective)
        append_record({"ts": datetime.now(timezone.utc).isoformat(), "activity": "recon", "subject_id": recon_id,
            "objective": selection.objective, "candidates": candidates, "jev_pick": choice.model,
            "jev_probability": choice.probability, "jev_decided_by": choice.decided_by,
            "scorer_pick": scored.pick, "scorer_abstained": scored.abstained, "scorer_reason": scored.reason},
            Path(project_root) / ".snodo" / "model_selection_shadow.jsonl")
    except Exception:
        print("\033[33mWarning: shadow model scoring failed; recon selection is unchanged.\033[0m", file=sys.stderr)
