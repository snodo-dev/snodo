"""Shared validator-runner for the engine and the MCP server.

FILE: snodo/validators/runner.py

The single implementation of "resolve validators → build context → dispatch
via the registry → apply severity caps".  Used by BOTH:

- the engine (`snodo.engine.validators.ValidatorRunner`), and
- the MCP server (`snodo.mcp.server.CoreToolHandler.handle_validate_task`).

Do not fork this logic into a second implementation.
"""

from __future__ import annotations

import copy
import logging
import random
import threading
import time
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from snodo.compiler.models import Protocol, Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.infrastructure.config import DEFAULT_MODEL, _VALIDATOR_TIMEOUT_SECONDS_DEFAULT
from snodo.infrastructure.completion_headers import wrap_completion_fn_with_headers
from snodo.validators.change import build_change_context
from snodo.validators.context import ValidatorBase, ValidatorContext
from snodo.validators.verdict_cache import compute_verdict_question, question_key, spec_subject as _spec_subject, tree_subject as _tree_subject
from snodo.validators.verdict_reuse import reused_result
from snodo.validators.read_set import OBSERVABLE_TOOLS, replay_read_set
from snodo.validators.plugin_tool_support import is_declared_tool
from snodo.validators import reasoning_effort
from snodo.validators.attempt_retry import LLM_JUDGE_TYPES, configure_validator_fallback, retry_once
from snodo.validators.criteria_citation import _is_command_only_check, enrich_result_with_criteria, extract_cited_indices as extract_cited_indices
from snodo.validators.ticket_rounds import failed_test_result, review_cache_subject

_configure_validator_fallback = configure_validator_fallback

logger = logging.getLogger(__name__)

# Kept as a compatibility alias for existing integrations and tests.
_wrap_completion_fn_with_headers = wrap_completion_fn_with_headers


def resolve_validators(
    protocol: Protocol, mode_id: str, phase: str = "pre_execute"
) -> Tuple[Optional[Any], List[Validator]]:
    """Resolve the validators for *mode_id* filtered to *phase*.

    Returns (mode, validators).  *mode* is None if the mode does not exist.
    """
    mode = protocol.get_mode(mode_id)
    if not mode:
        return None, []
    validators: List[Validator] = [
        v for v in (
            protocol.get_validator(vid) for vid in mode.validators
        )
        if v is not None and v.evaluation_phase == phase
    ]
    return mode, validators


def _context_model(context: Any) -> Optional[str]:
    """The effective model bound to *context*, or None when unknown."""
    model = getattr(context, "model", None)
    return model if isinstance(model, str) and model else None


def _with_model(result: Any, model: Optional[str]) -> Any:
    """Stamp the effective *model* on a fresh result.

    A reused verdict keeps whatever model information it already carries and
    gains none, so its record shape is unchanged. A missing model leaves the
    result untouched (absent means unknown).
    """
    if result is None or not isinstance(model, str) or not model or getattr(result, "reused", False):
        return result
    try:
        result.model = model
    except Exception:  # noqa: BLE001 — a test double may refuse assignment
        return result
    return result


def _is_command_only_validator(v: Any, reg: Any) -> bool:
    """True when *v* only runs a command and calls no model."""
    vtype = getattr(v, "validator_type", None)
    if vtype == "quality":
        return True
    cls = reg.lookup(vtype) if reg is not None else None
    return vtype != "protocol" and isinstance(cls, type) and issubclass(cls, ValidatorBase) and _is_command_only_check(v, cls)


def _without_model(result: Any) -> Any:
    """Clear the model on a fresh result of a command-only check."""
    if result is None or getattr(result, "reused", False):
        return result
    try:
        result.model = None
    except Exception:  # noqa: BLE001 — a test double may refuse assignment
        return result
    return result



# ---------------------------------------------------------------------------
# Verdict cache (#246)
# ---------------------------------------------------------------------------

#: Sentinel types that must never be stored as a verdict: an error and a pass
#: whose gate was skipped are not judgements.  Persisting one would turn the
#: absence of a judgement into a durable claim that one was made.
def _is_cacheable_verdict(result: Any) -> bool:
    """Return True only for a genuine, freshly-computed verdict."""
    if result is None:
        return False
    if getattr(result, "error", False):
        return False
    if getattr(result, "skipped", False):
        return False
    if not getattr(result, "cacheable", True):
        return False
    return True


def _uses_replayable_workspace_reads(v: Validator, context: ValidatorContext) -> bool:
    """Whether pre-execute judge inputs can be verified by replaying reads."""
    declared = getattr(v, "tools", None) or []
    return bool(
        getattr(context, "phase", "") == "pre_execute"
        and declared
        and set(declared) <= OBSERVABLE_TOOLS
        and context.workspace_mcp is not None
        and context.completion_fn is not None
    )


def _judge_reads_tree(v: Validator, context: ValidatorContext) -> bool:
    """True when this dispatch will run a git-reading tool loop."""
    declared = getattr(v, "tools", None) or []
    return bool(
        declared
        and not _uses_replayable_workspace_reads(v, context)
        and context.workspace_mcp is not None
        and context.git_mcp is not None
        and context.completion_fn is not None
    )


def _tree_subject_for(context: ValidatorContext) -> Optional[str]:
    """Return the tree subject, honouring the once-per-pass precomputation."""
    if getattr(context, "verdict_tree_subject_ready", False):
        return context.verdict_tree_subject
    return _tree_subject(context)


def _verdict_subject_kind(
    v: Validator, context: ValidatorContext, reg: Any
) -> Optional[str]:
    """Classify what this judge's answer depends on: ``"tree"``, ``"spec"``,
    ``"spec+tree"``, None.

    Judges that read the repository use its tree subject.  Post-execute
    judgements about produced work also depend on the criteria in the spec,
    so spec-reading judges use a composite spec-and-tree subject in either
    phase.  Validators explicitly declaring ``cache_subject = "tree"`` keep
    tree-only keying when they do not read the spec (for example, the quality
    gate).  Pre-execute spec-only judges remain keyed on the spec.
    """
    always_register = {"quality", "protocol", "review"}
    cls = reg.lookup(v.validator_type) if (v.criteria or v.validator_type in always_register) else None
    declared = getattr(cls, "cache_subject", None) if cls is not None else None
    if declared == "ticket+tree+round":
        return declared

    if _uses_replayable_workspace_reads(v, context):
        return "spec+read_set"

    if _judge_reads_tree(v, context):
        # Explicit tree-only validators do not depend on the task criteria.
        if declared == "tree" and v.validator_type == "quality":
            return "tree"
        return "spec+tree"

    kind = (
        "spec" if declared == "tree" and getattr(cls, "cache_reads_spec", False)
        else declared
    )
    if kind is None and cls is None and context.completion_fn is not None and v.criteria:
        # The fallback single-completion LLM path reads the task spec.
        kind = "spec"

    if kind == "tree":
        return "tree"
    if kind == "spec":
        if getattr(context, "phase", "") == "post_execute":
            return "spec+tree"
        return "spec"
    return None


#: Subject kinds whose judge reads the repository, so their subject digests it.
_TREE_READING_KINDS = ("tree", "spec+tree", "ticket+tree+round")


def _verdict_subject(
    v: Validator, context: ValidatorContext, reg: Any
) -> Tuple[Optional[str], bool]:
    """Return ``(subject, cacheable)`` for this judge.

    The subject is what the judge's answer actually depends on (see
    :func:`_verdict_subject_kind`).  A tree subject is precomputed once per
    validate pass (see :func:`run_validators`); the fallback here is for
    direct dispatch calls that bypass the runner.
    """
    kind = _verdict_subject_kind(v, context, reg)
    if kind == "ticket+tree+round":
        subject = review_cache_subject(context, _tree_subject_for(context))
        return subject, subject is not None
    if kind == "tree":
        subject = _tree_subject_for(context)
        return subject, subject is not None
    if kind == "spec+tree":
        tree = _tree_subject_for(context)
        if tree is None:
            return None, False
        return _spec_subject(context, v) + "|" + tree, True
    if kind in ("spec", "spec+read_set"):
        return _spec_subject(context, v), True
    return None, False


def dispatch_validator(
    v: Validator, context: ValidatorContext, reg: Any
) -> ValidatorResult:
    """Resolve *v*'s class via the registry and evaluate it.

    The single point where a verdict is produced, and therefore where a
    verdict is cached (#246).  The cached value is what the judge returned,
    before any severity cap the protocol applies afterwards, so a reused
    verdict is capped exactly like a fresh one.

    Never raises — failures become ``error=True`` ValidatorResults (which the
    policy evaluator maps to ``validator_error`` / fail-closed). A cache fault
    instead becomes a miss, never an unusable verdict or an operational halt.
    """
    cache = getattr(context, "verdict_cache", None)
    key: Optional[str] = None
    question = None
    if cache is not None:
        try:
            subject, cacheable = _verdict_subject(v, context, reg)
            if cacheable and subject:
                mode = getattr(context, "current_mode", None)
                mode_id = getattr(mode, "mode_id", None) or getattr(context, "mode_name", "")
                protocol = getattr(context, "protocol", None)
                task = context.task
                wave = (getattr(v, "tooling", None) or {}).get("scope") == "wave"
                subject_id = (task.wave_id or "") if wave else task.id
                question = compute_verdict_question(
                    validator_id=v.validator_id,
                    validator_type=v.validator_type,
                    criteria=v.criteria,
                    tools=v.tools,
                    model=context.model,
                    protocol_id=str(getattr(protocol, "protocol_id", "") or ""),
                    protocol_version=str(getattr(protocol, "version", "") or ""),
                    mode_id=str(mode_id or ""),
                    phase=getattr(context, "phase", ""),
                    subject=subject,
                    subject_kind=_verdict_subject_kind(v, context, reg) or "",
                    subject_id=subject_id,
                    max_tokens=getattr(context, "max_tokens", None),
                    max_tool_turns=getattr(context, "max_tool_turns", None),
                    decision_shortlist_path=getattr(context, "decision_shortlist_path", None),
                    decision_shortlist_limit=getattr(context, "decision_shortlist_limit", None),
                    decision_rules=getattr(protocol, "decision_rules", None), reasoning_effort=reasoning_effort.resolve_reasoning_effort(v, getattr(context, "reasoning_effort", None)),
                )
                key = question_key(question)
                cached = cache.get(key)
                if _uses_replayable_workspace_reads(v, context):
                    entries = cached.get("read_set") if isinstance(cached, dict) else None
                    try:
                        replayed = bool(
                            isinstance(entries, list) and entries
                            and replay_read_set(
                                entries, context.workspace_mcp, context.git_mcp,
                                context.task.spec,
                            )
                        )
                    except Exception as e:  # noqa: BLE001 — replay faults are misses
                        logger.debug("Verdict read-set replay failed: %s", e)
                        replayed = False
                    if not replayed:
                        cached = None
                result = reused_result(cached, key, question)
                if result is not None:
                    logger.debug("Verdict cache hit for validator %s (%s)", v.validator_id, context.phase)
                    return result
        except Exception as e:  # noqa: BLE001 — cache must never halt a run
            logger.debug("Verdict cache lookup failed (judging fresh): %s", e)
            key = None

    result = _with_model(
        _evaluate_validator(v, context, reg),
        None if _is_command_only_validator(v, reg) else _context_model(context),
    )

    read_set_required = _uses_replayable_workspace_reads(v, context)
    if (cache is not None and key is not None and _is_cacheable_verdict(result)
            and (not read_set_required or bool(getattr(result, "read_set", None)))):
        try:
            cache.put(key, result, question=question)
        except Exception as e:  # noqa: BLE001 — cache writes must never halt
            logger.debug("Verdict cache store failed (verdict stands): %s", e)
    return result


def _evaluate_validator(v: Validator, context: ValidatorContext, reg: Any) -> ValidatorResult:
    """Evaluate a judge and allow one bounded retry for operational LLM errors."""
    result = _evaluate_validator_once(v, context, reg)
    if v.validator_type in LLM_JUDGE_TYPES:
        reason = str(getattr(result, "justification", ""))
        if (getattr(result, "error", False) and ("(TimeoutError):" in reason or "(Timeout):" in reason or "validator call timed out after" in reason.lower())):
            return result
        return retry_once(
            result, lambda: _evaluate_validator_once(v, context, reg),
            v.validator_id, getattr(context, "progress_callback", None),
        )
    return result


def _evaluate_validator_once(v: Validator, context: ValidatorContext, reg: Any) -> ValidatorResult:
    """Evaluate *v* with no cache in the way (the judge itself)."""
    always_register = {"quality", "protocol", "review"}
    cls = reg.lookup(v.validator_type) if (
        v.criteria or v.validator_type in always_register
    ) else None
    if cls is not None:
        try:
            instance = cls(validator_spec=v)
            configure_validator_fallback(instance, v, context)
            instance._timeout_seconds = float(getattr(context, "timeout_seconds", _VALIDATOR_TIMEOUT_SECONDS_DEFAULT))
            result = instance.evaluate(context)
        except Exception as e:  # noqa: BLE001 — validator isolation boundary
            # Isolation must not destroy the cause: the halt will say
            # validator_error, and the operator needs the failure's type and
            # message without re-running under a debug switch. The type names
            # the class of fault (an auth rejection is not a syntax error);
            # it goes into the log and into the surfaced justification.
            logger.warning(
                "Validator %s (%s) raised: %s: %s",
                v.validator_id, v.validator_type, type(e).__name__, e,
                exc_info=True,
            )
            result = ValidatorResult(
                validator_id=v.validator_id,
                severity="blocker",
                justification=f"Validator error ({type(e).__name__}): {e}",
                error=True,
                model=None if _is_command_only_validator(v, reg) else _context_model(context),
            )
        return enrich_result_with_criteria(
            result,
            v.criteria,
            allow_number_fallback=not _is_command_only_check(v, cls),
        )

    if context.completion_fn and v.criteria:
        from snodo.validators.llm_validator import LLMValidator

        try:
            instance = LLMValidator(validator_spec=v)
            configure_validator_fallback(instance, v, context)
            result = instance.evaluate(context)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "LLM validation for %s failed: %s: %s",
                v.validator_id, type(e).__name__, e,
                exc_info=True,
            )
            result = ValidatorResult(
                validator_id=v.validator_id,
                severity="blocker",
                justification=f"LLM validation failed ({type(e).__name__}): {e}",
                error=True,
                model=None if _is_command_only_validator(v, reg) else _context_model(context),
            )
        return enrich_result_with_criteria(result, v.criteria)

    if v.criteria:
        result = ValidatorResult(
            validator_id=v.validator_id,
            severity="blocker",
            justification=f"LLM unavailable for {v.validator_type} validation",
            error=True,
            model=None if _is_command_only_validator(v, reg) else _context_model(context),
        )
        return enrich_result_with_criteria(result, v.criteria)

    result = ValidatorResult(
        validator_id=v.validator_id,
        severity="warn",
        justification=f"No criteria configured for {v.validator_type} — nothing to evaluate",
        model=None if _is_command_only_validator(v, reg) else _context_model(context),
    )
    return enrich_result_with_criteria(result, v.criteria)


def _completion_for_validator(
    context_completion_fn: Any,
    shared_completion_fn: Any,
    effective_model: str,
    default_model: str,
    task_id: str,
) -> Any:
    """Return this validator's model-bound completion, or None if impossible."""
    if effective_model == default_model:
        return context_completion_fn
    if shared_completion_fn is None:
        return context_completion_fn
    base_fn = getattr(shared_completion_fn, "func", None)
    if base_fn is None:
        return None
    rebound = build_completion_fn(effective_model, base_fn)
    return wrap_completion_fn_with_headers(rebound, task_id) if task_id else rebound


def _completion_binding_error(validator: Validator, model: str) -> ValidatorResult:
    return ValidatorResult(
        validator_id=validator.validator_id, severity="blocker",
        justification=(f"Validator {validator.validator_id} could not bind model {model}: "
                       "shared completion function cannot be rebound"), error=True,
        model=model,
    )


def run_validators(
    protocol: Protocol,
    validators: List[Validator],
    task: Task,
    phase: str = "pre_execute",
    completion_fn: Any = None,
    default_model: str = DEFAULT_MODEL,
    validator_config: Any = None,
    workspace_mcp: Any = None,
    git_mcp: Any = None,
    current_mode: str = "",
    authorized_decisions: Optional[List[str]] = None,
    decision_issuer: Any = None,
    session_id: str = "",
    audit_log: Any = None,
    dispatch_fn: Any = None,
    progress_cb: Any = None,
    verdict_cb: Any = None,
    artifacts: Optional[List[str]] = None,
    base_ref: Optional[str] = None,
    verdict_cache: Any = None,
    wave_specs: Optional[List[str]] = None,
    wave_results: Optional[Dict[str, ValidatorResult]] = None,
    progress_interval: float = 60.0,
) -> Tuple[List[ValidatorResult], Dict[str, str]]:
    """Run a list of validators against a task and return ordered results.

    This is the shared multi-validator runner.  *dispatch_fn* defaults to
    :func:`dispatch_validator`; the engine passes its own ``_dispatch_one``
    method so tests can monkey-patch it (see tests/engine/test_validator_model_override.py).

    Two callbacks carry two different things and never share a signature:
    *progress_cb* receives ongoing-work narration as a single string (a
    validator starting, a tool turn, a validator finishing); *verdict_cb*
    receives a landed verdict as ``(validator_id, ValidatorResult)``.  Each is
    wrapped in a :class:`ProgressSink` before any validator sees it, so a
    broken sink is reported once and can never halt the quorum.

    *artifacts* is the list of produced file paths (post-execute only; empty
    for pre-execute).  It is carried on the ValidatorContext so a validator
    that judges the produced work (e.g. the acceptance validator) can see what
    was produced.

    Returns (results, cap_originals) where ``cap_originals`` maps a validator
    id to its original (pre-cap) severity when a severity_cap was applied.

    Results carrying ``error=True`` are never capped: a validator crash is an
    operational fault, not a severity judgement, and capping it would drop the
    error flag and bypass the fail-closed ``error_count > 0 → HALT`` path in
    ``PolicyEvaluator.evaluate``.
    """
    from snodo.engine.progress import ensure_progress_sink
    from snodo.validators.registry import _default_registry as reg

    if dispatch_fn is None:
        dispatch_fn = dispatch_validator

    progress_sink = ensure_progress_sink(progress_cb, "validator progress")
    verdict_sink = ensure_progress_sink(verdict_cb, "validator verdict")

    mode_obj = protocol.get_mode(current_mode)
    _vcfg = validator_config
    if _vcfg is None:
        from snodo.infrastructure.config import load_llm_config, ConfigLoadError

        try:
            _vcfg = load_llm_config().validator
        except ConfigLoadError as e:
            return [
                ValidatorResult(
                    validator_id="config",
                    severity="blocker",
                    justification=f"Config error: {e}",
                )
            ], {}

    # Wrap completion_fn with task-scoped header injection. Headers cannot
    # be bound at build time (task_id not available yet) but must be resolved
    # at call time. This wrapper makes headers reach every call site by
    # construction — no validator can omit them.
    task_aware_completion_fn = completion_fn
    if completion_fn is not None and task.id:
        task_aware_completion_fn = wrap_completion_fn_with_headers(completion_fn, task.id)

    context = ValidatorContext(
        task=task,
        current_mode=mode_obj,
        protocol=protocol,
        artifacts=list(artifacts or []),
        audit_log=audit_log,
        mode_name=mode_obj.name if mode_obj else "",
        mode_tools=list(mode_obj.tools) if mode_obj else [],
        mode_transitions=dict(mode_obj.transitions) if mode_obj else {},
        mode_validator_refs=list(mode_obj.validators) if mode_obj else [],
        completion_fn=task_aware_completion_fn,
        model=default_model,
        working_directory=str(Path.cwd()) if not workspace_mcp
        else str(getattr(workspace_mcp, "project_root", Path.cwd())),
        workspace_mcp=workspace_mcp,
        git_mcp=git_mcp,
        phase=phase,
        max_tokens=_vcfg.max_tokens,
        max_tool_turns=_vcfg.max_tool_turns,
        job_id=session_id,
        task_id=task.id,
        progress_callback=progress_sink,
        verdict_callback=verdict_sink,
        base_ref=base_ref,
        verdict_cache=verdict_cache,
        wave_specs=list(wave_specs) if wave_specs is not None else None,
    )
    context.timeout_seconds = getattr(_vcfg, "timeout_seconds", None) or _VALIDATOR_TIMEOUT_SECONDS_DEFAULT

    # Build each fallback independently so provider binding and task headers
    # use the model actually requested, including for per-validator overrides.
    context.reasoning_effort, fallback_models = getattr(_vcfg, "reasoning_effort", None), list(getattr(_vcfg, "fallback", None) or [])
    base_completion = getattr(completion_fn, "func", None)
    model_alternatives = []
    if fallback_models and base_completion is not None:
        for fallback_model in fallback_models:
            rebound = build_completion_fn(fallback_model, base_completion)
            if task.id:
                rebound = wrap_completion_fn_with_headers(rebound, task.id)
            model_alternatives.append((fallback_model, rebound))
    context.model_alternatives = model_alternatives

    # The produced change is read ONCE here, before the validator pool
    # starts, and shared by every post-execute judge through the context
    # (Fixes #267): reconstruction of "what did the coder do" is the
    # engine's job, not the judge's, and it must not depend on whether the
    # project's protocol happened to grant read_diff_between_refs.
    # Pre-execute judges review a proposal and get nothing.
    if phase == "post_execute":
        context.change_context = build_change_context(git_mcp, base_ref)

    # The tree does not move within a validate pass, so digest it once here,
    # before the pool starts: every tree-keyed judge shares the digest, the
    # git read happens once rather than once per validator, and it never runs
    # concurrently under the pool.
    if verdict_cache is not None:
        try:
            if any(_verdict_subject_kind(v, context, reg) in _TREE_READING_KINDS
                   for v in validators):
                context.verdict_tree_subject = _tree_subject(context)
                context.verdict_tree_subject_ready = True
        except Exception as e:  # noqa: BLE001 — subject faults only disable reuse
            logger.debug("Verdict cache tree identity unavailable: %s", e)
            context.verdict_tree_subject = None
            context.verdict_tree_subject_ready = True

    # Resolve the effective Jev policy once, then decide eligible validator
    # models before submitting any validation work (preserving dispatch order).
    selection = None
    selection_reason = None
    selection_root = context.working_directory
    # Settings follow the task's working directory; when the workspace is a
    # task worktree, project evidence and the comparison record live in the
    # main checkout so worktrees share the project's history.
    from snodo.infrastructure.main_checkout import main_checkout_root
    evidence_root = selection_root
    if workspace_mcp is not None:
        evidence_root = str(main_checkout_root(Path(selection_root)))
    try:
        from snodo.model_selection_config import resolve_model_selection
        selection, selection_reason = resolve_model_selection(Path(selection_root))
    except Exception as exc:  # noqa: BLE001 — selection must never halt validation
        selection_reason = str(exc)
    if selection_reason:
        print(f"\033[33mWarning: invalid model_selection in user config: {selection_reason}; using the configured validator model.\033[0m", file=sys.stderr)

    # Resolve set_model overrides once per pass
    overrides: Dict[str, str] = {}
    if authorized_decisions and decision_issuer:
        verified = decision_issuer.find_set_model_overrides(authorized_decisions)
        for payload in verified:
            scope = payload.get("scope", "")
            if scope.startswith("validator:"):
                vid = scope.split(":", 1)[1]
                overrides[vid] = payload.get("proposed_model", "")

    selected_models: Dict[str, str] = {}
    selection_failures = False
    try:
        candidates = list(dict.fromkeys(_vcfg.model_names()))
    except Exception:
        candidates = []
    selection_enabled = bool(selection and selection.selector == "jev" and "validators" in selection.applied_to and len(candidates) > 1)

    def _selection_needed(v: Validator) -> bool:
        if overrides.get(v.validator_id) or v.model:
            return False
        cls = reg.lookup(v.validator_type)
        # Protocol adherence is a model-backed judge that legacy registry code
        # does not subclass LLMValidator; every other non-LLM class is
        # command-only and has no model to choose.
        if v.validator_type != "protocol" and _is_command_only_check(v, cls):
            return False
        if (v.scope == "wave" and wave_results is not None
                and wave_results.get(v.validator_id) is not None):
            return False
        return True

    eligible = [v for v in validators if _selection_needed(v)]
    shadow_enabled = bool(selection_enabled and eligible and getattr(selection, "scorer", "off") == "shadow")
    shadow_history = []
    if shadow_enabled:
        try:
            from snodo.infrastructure.validator_model_shadow import read_validator_history
            shadow_history = read_validator_history(evidence_root, candidates)
        except Exception:
            # Shadow comparison is observational and must never affect validation.
            shadow_history = []
    if selection_enabled and eligible:
        notes = _vcfg.model_notes()
        try:
            from snodo.infrastructure.model_catalog import describe
        except Exception:
            def describe(model: str) -> Optional[str]:
                return None
        base_descriptions: Dict[str, Any] = {}
        for model in candidates:
            try:
                base_descriptions[model] = notes.get(model) or describe(model)
            except Exception:
                base_descriptions[model] = notes.get(model)

        try:
            from snodo.infrastructure.inflight_load import count_inflight_by_model
            from snodo.infrastructure.model_evidence import add_load_hint
            load_counts = count_inflight_by_model(evidence_root, candidates)
        except Exception:
            load_counts = add_load_hint = None

        evidence_hours = getattr(selection, "evidence_window_hours", 3)
        if isinstance(evidence_hours, bool) or not isinstance(evidence_hours, (int, float)):
            evidence_hours = 0
        evidence_history: Optional[Dict[str, Any]] = None
        evidence_events: Optional[List[Any]] = None
        if evidence_hours > 0:
            try:
                from snodo.infrastructure.model_history import _collect_job_usage
                from snodo.infrastructure.model_evidence import recent_validator_evidence
                histories = recent_validator_evidence(
                    _collect_job_usage(Path(evidence_root)), candidates, evidence_hours, time.time(),
                )
                evidence_history = histories[None]
            except Exception as exc:  # noqa: BLE001 — evidence must never halt selection
                logger.debug("Validator model evidence unavailable: %s", exc)
            try:
                reader = getattr(audit_log, "iter_history", None)
                if audit_log is not None and callable(reader):
                    evidence_events = list(reader())
                else:
                    from snodo.infrastructure.audit import iter_audit_history
                    evidence_events = list(iter_audit_history(
                        Path(evidence_root) / ".snodo" / "audit.log",
                    ))
            except Exception as exc:  # noqa: BLE001 — evidence must never halt selection
                logger.debug("Validator outcome evidence unavailable: %s", exc)
                evidence_events = []

        def descriptions_for(validator_id: str) -> Dict[str, Any]:
            if (evidence_hours <= 0 or evidence_history is None
                    or evidence_events is None):
                return base_descriptions
            try:
                from snodo.infrastructure.model_evidence import (
                    build_evidence_sentence, compose_description,
                )
                from snodo.infrastructure.validator_outcomes import (
                    aggregate_model_outcomes,
                )
                outcomes = aggregate_model_outcomes(
                    evidence_events, evidence_hours, validator_id=validator_id,
                )
                composed: Dict[str, Any] = {}
                for model in candidates:
                    stats = histories.get(validator_id, {}).get(model)
                    fallback = stats is None or stats.checks < 3
                    if fallback:
                        stats = evidence_history.get(model)
                    outcome = outcomes.get(model)
                    sentence = build_evidence_sentence(
                        evidence_hours,
                        stats.calls if stats is not None else 0,
                        stats.avg_seconds if stats is not None else None,
                        stats.avg_output_tokens if stats is not None else None,
                        stats.error_rate if stats is not None else None,
                        outcome.warn_share if outcome is not None else None,
                        outcome.block_share if outcome is not None else None,
                        outcome.verdicts if outcome is not None else 0,
                        checks=stats.checks if stats is not None else None,
                        avg_check_seconds=stats.avg_check_seconds if stats is not None else None,
                        avg_calls_per_check=stats.avg_calls_per_check if stats is not None else None,
                        avg_check_output_tokens=stats.avg_check_output_tokens if stats is not None else None,
                    )
                    if fallback and sentence:
                        if stats is not None and stats.checks and stats.calls:
                            calls = f"{stats.calls} call" + ("s" if stats.calls != 1 else "")
                            sentence = sentence.replace(": ", f": {calls} (all checks), ", 1)
                        else:
                            sentence = (sentence.replace(":", " (all checks):", 1) if ":" in sentence
                                        else sentence.removesuffix(".") + " (all checks).")
                    composed[model] = compose_description(
                        sentence, base_descriptions.get(model), 500,
                    )
                return composed
            except Exception as exc:  # noqa: BLE001 — evidence never blocks selection
                logger.debug("Validator model evidence unavailable for %s: %s", validator_id, exc)
                return base_descriptions

        def with_load_hint(validator_id: str) -> Dict[str, Any]:
            descriptions = descriptions_for(validator_id)
            if load_counts is None or add_load_hint is None:
                return descriptions
            try:
                return add_load_hint(descriptions, load_counts)
            except Exception:
                return descriptions

        temperature = getattr(selection, "temperature", 0)
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            temperature = 0
        min_share = getattr(selection, "min_share", 0)
        if isinstance(min_share, bool) or not isinstance(min_share, (int, float)):
            min_share = 0
        floors: Dict[str, float] = {}
        if temperature > 0 and min_share > 0 and evidence_history is not None:
            for model in candidates:
                stats = evidence_history.get(model)
                calls = getattr(stats, "calls", 0) if stats is not None else 0
                if isinstance(calls, bool) or not isinstance(calls, (int, float)):
                    calls = 0
                if calls < 10:
                    floors[model] = float(min_share)
        rng = random.Random() if temperature > 0 else None  # noqa: S311 — load spreading, not secrets
        sampler = None
        if temperature > 0:
            try:
                from snodo_validator_tool_jev.selector import sample_choice as sampler
            except Exception:  # noqa: BLE001 — sampling is optional
                sampler = None

        selection_model = getattr(selection, "model", None)

        def choose(v: Validator) -> Tuple[str, Any, int]:
            from snodo_validator_tool_jev.selector import choose_model
            task_spec = task.root_spec or task.spec
            task_text = f"{task_spec}\n\nValidator criteria ({v.validator_id}):\n" + "\n".join(v.criteria or [])
            options: Dict[str, Any] = {"descriptions": with_load_hint(v.validator_id)}
            if selection_model:
                options["provider_model"] = selection_model
            choice = choose_model(candidates, selection.objective, task_text, **options)
            return v.validator_id, choice, len(task_text)
        with ThreadPoolExecutor(max_workers=max(1, min(len(eligible), 8))) as chooser_pool:
            choice_futures = [chooser_pool.submit(choose, v) for v in eligible]
            for future in as_completed(choice_futures):
                try:
                    vid, choice, task_text_length = future.result()
                    chosen_model = choice.model
                    sample_info = None
                    if temperature > 0 and sampler is not None:
                        try:
                            sampled_model, sample_info = sampler(
                                choice, candidates, temperature, floors, rng,
                            )
                            if choice.decided_by != "default" and sampled_model in candidates:
                                chosen_model = sampled_model
                        except Exception:  # noqa: BLE001 — sampling must not halt selection
                            chosen_model = choice.model
                            sample_info = None
                    sampled_pick = bool(
                        sample_info is not None and sample_info.sampled
                        and choice.decided_by != "default"
                    )
                    if shadow_enabled:
                        try:
                            from snodo.infrastructure.validator_model_shadow import record_validator_shadow
                            shadow_kwargs: Dict[str, Any] = {}
                            if sample_info is not None:
                                shadow_kwargs = {
                                    "sampled": sampled_pick,
                                    "temperature": sample_info.temperature,
                                    "jev_argmax": sample_info.top_model,
                                }
                            record_validator_shadow(
                                evidence_root, session_id or task.id, vid,
                                selection.objective, candidates,
                                chosen_model if chosen_model in candidates else None,
                                choice.decided_by,
                                sample_info.probability if sample_info is not None
                                else getattr(choice, "probability", None),
                                shadow_history,
                                getattr(choice, "probabilities", None),
                                getattr(choice, "confidence", None),
                                task_text_length,
                                **shadow_kwargs,
                            )
                        except Exception:  # noqa: S110 — shadow recording is intentionally silent
                            pass
                    if choice.decided_by != "default" and chosen_model in candidates:
                        selected_models[vid] = chosen_model
                        if progress_sink is not None:
                            if sampled_pick:
                                probability = sample_info.probability
                                sampled_suffix = ", sampled=true"
                            else:
                                probability = getattr(choice, "probability", None)
                                sampled_suffix = ""
                            probability_suffix = f", p={probability:.2f}" if probability is not None else ""
                            probabilities = getattr(choice, "probabilities", None)
                            runner_up_suffix = ""
                            if isinstance(probabilities, dict):
                                ranked = sorted(probabilities.items(), key=lambda item: item[1], reverse=True)
                                runner_up = next((item for item in ranked if item[0] != choice.model), None)
                                if runner_up is not None:
                                    runner_up_suffix = f", runner_up={runner_up[0]} (p={runner_up[1]:.2f})"
                            progress_sink(f"    {vid}: model selected {chosen_model} (decided_by={choice.decided_by}{sampled_suffix}{probability_suffix}{runner_up_suffix})")
                    else:
                        selection_failures = True
                except Exception:
                    selection_failures = True
        if selection_failures:
            print("\033[33mWarning: Jev model selection could not decide; using the configured validator model.\033[0m", file=sys.stderr)

    def effective_validator_model(v: Validator) -> str:
        return overrides.get(v.validator_id) or v.model or selected_models.get(v.validator_id) or default_model or DEFAULT_MODEL

    results_by_id: Dict[str, ValidatorResult] = {}
    cap_originals: Dict[str, str] = {}

    # A plan runner supplies wave verdicts computed before any task dispatch.
    # They remain in each task's quorum; only their evaluation moves out of the
    # task pool.  A missing mapping preserves direct task-runner behaviour for
    # callers that do not participate in plan wave dispatch.
    if wave_results is not None:
        for v in validators:
            if v.scope == "wave":
                result = wave_results.get(v.validator_id)
                if result is not None:
                    if isinstance(result, dict):
                        result = ValidatorResult.model_validate(result)
                    results_by_id[v.validator_id] = copy.deepcopy(result)

    started_at: Dict[str, float] = {}
    started_lock = threading.Lock()

    def _dispatch_with_progress(v: Validator, ctx: ValidatorContext) -> ValidatorResult:
        # Emitted from inside the worker, not at submit time: with a bounded
        # pool a queued validator has not started yet, and an operator watching
        # "which are still out" must not be told otherwise.
        command_only = _is_command_only_validator(v, reg)
        model = None if command_only else _context_model(ctx)
        if progress_sink is not None:
            model_suffix = f" (model {model})" if model else ""
            progress_sink(f"    {v.validator_id}: started{model_suffix}")
        with started_lock:
            started_at[v.validator_id] = time.monotonic()
        result = dispatch_fn(v, ctx, reg)
        return _without_model(result) if command_only else _with_model(result, model)

    # Checks that cite independent execution evidence run after the other
    # post-execute validators have produced their results.
    deferred_after_tests = [
        v for v in validators
        if phase == "post_execute"
        and getattr(reg.lookup(v.validator_type), "waits_for_tests", False)
        and v.validator_id not in results_by_id
        and any(candidate.validator_type == "quality" for candidate in validators)
    ]
    active_validators = [v for v in validators if v not in deferred_after_tests]

    with ThreadPoolExecutor(max_workers=max(1, min(len(active_validators), 4))) as executor:
        futures = {}
        for v in active_validators:
            if v.validator_id in results_by_id:
                continue
            effective_model = effective_validator_model(v)
            ctx = copy.copy(context)
            ctx.model = effective_model
            ctx.completion_fn = _completion_for_validator(
                ctx.completion_fn, completion_fn, effective_model, default_model, task.id
            )
            if completion_fn is not None and effective_model != default_model and ctx.completion_fn is None:
                futures[executor.submit(_completion_binding_error, v, effective_model)] = v.validator_id
                continue
            ctx.max_tool_turns, ctx.reasoning_effort = v.max_tool_turns or _vcfg.max_tool_turns, reasoning_effort.resolve_reasoning_effort(v, getattr(_vcfg, "reasoning_effort", None))
            ctx.decision_shortlist_path, ctx.decision_shortlist_limit = v.decision_shortlist_path, v.decision_shortlist_limit
            future = executor.submit(_dispatch_with_progress, v, ctx)
            futures[future] = v.validator_id

        pending = set(futures)
        last_progress: Dict[str, float] = {}
        while pending:
            completed, pending = wait(
                pending, timeout=max(0.01, progress_interval),
                return_when=FIRST_COMPLETED,
            )
            now = time.monotonic()
            if progress_sink is not None:
                with started_lock:
                    starts = dict(started_at)
                for future in pending:
                    vid = futures[future]
                    started = starts.get(vid)
                    if (started is not None and not future.done()
                            and now - started >= progress_interval
                            and now - last_progress.get(vid, started) >= progress_interval):
                        elapsed_minutes = max(1, int((now - started) // 60))
                        progress_sink(
                            f"    {vid}: still running ({elapsed_minutes}m)"
                        )
                        last_progress[vid] = now
            for future in completed:
                vid = futures[future]
                try:
                    result = future.result()
                except Exception as e:  # noqa: BLE001
                    logger.warning(
                        "Validator %s failed outside the dispatch boundary: %s: %s",
                        vid, type(e).__name__, e,
                        exc_info=True,
                    )
                    v_obj = next((v for v in validators if v.validator_id == vid), None)
                    result = ValidatorResult(
                        validator_id=vid,
                        severity="blocker",
                        justification=f"Validator error ({type(e).__name__}): {e}",
                        error=True,
                        model=None if (v_obj and _is_command_only_validator(v_obj, reg)) else effective_validator_model(v_obj) if v_obj else None,
                    )
                if progress_sink is not None:
                    progress_sink(f"    {vid}: finished")
                if result is not None:
                    v_obj = next((v for v in validators if v.validator_id == vid), None)
                    missing_access = getattr(result, "tool_access_missing", None)
                    tool_access_enabled = (
                        v_obj is not None
                        and getattr(v_obj, "check_tool_access", False)
                        and isinstance(missing_access, dict)
                    )
                    capability = (
                        missing_access.get("capability")
                        if tool_access_enabled else None
                    )
                    declared_capability = bool(
                        capability
                        and is_declared_tool(capability, getattr(v_obj, "tools", None))
                    )
                    if declared_capability and missing_access.get("criterion"):
                        logger.warning(
                            "Validator %s reported missing capability '%s', but it "
                            "is one of its declared tools (%s); report ignored, "
                            "verdict kept as '%s'.",
                            v_obj.validator_id,
                            capability,
                            ", ".join(v_obj.tools or []) or "(none)",
                            result.severity,
                        )
                    if (
                        tool_access_enabled
                        and missing_access.get("criterion")
                        and capability
                        and not declared_capability
                    ):
                        criterion = missing_access["criterion"]
                        result = ValidatorResult(
                            validator_id=result.validator_id,
                            severity="blocker",
                            justification=(
                                f"Criterion '{criterion}' cannot be verified: "
                                f"missing capability '{capability}', which is outside "
                                f"this validator's declared tools ({', '.join(v_obj.tools) or '(none)'}). "
                                "Run a recon and fold its findings into a smaller or "
                                "more detailed spec before re-validating."
                            ),
                            cited_criteria=result.cited_criteria,
                            tool_access_missing=missing_access,
                            reused=getattr(result, "reused", False),
                            cache_provenance=getattr(result, "cache_provenance", None),
                            model=getattr(result, "model", None),
                        )
                    tool_access_refusal = (
                        tool_access_enabled
                        and not declared_capability
                        and result.severity == "blocker"
                    )
                    is_recovery = (getattr(task, "depth", 0) > 0 or bool(getattr(task, "prior_failures", None)))
                    if (
                        not tool_access_refusal
                        and phase == "pre_execute"
                        and is_recovery
                        and result.severity in ("warn", "blocker")
                        and not getattr(result, "error", False)
                    ):
                        original_severity = result.severity
                        cap_originals[result.validator_id] = original_severity
                        result = ValidatorResult(
                            validator_id=result.validator_id,
                            severity="pass",
                            justification=f"[Pre-execute recovery finding ({original_severity}): non-blocking evidence for coder] {result.justification}",
                            cited_criteria=result.cited_criteria,
                            severity_original=original_severity,
                            reused=getattr(result, "reused", False),
                            cache_provenance=getattr(result, "cache_provenance", None),
                            model=getattr(result, "model", None),
                        )
                        if audit_log is not None:
                            _cap_data = {
                                "validator_id": result.validator_id,
                                "original": original_severity,
                                "capped": "pass",
                                "reason": "pre_execute_recovery_tree_state",
                            }
                            if session_id:
                                _cap_data["session_id"] = session_id
                            audit_log.append_event("severity_cap_applied", _cap_data)
                    elif (
                        not tool_access_refusal
                        and v_obj is not None
                        and v_obj.severity_cap is not None
                        and not getattr(result, "error", False)
                        and result.severity is not None
                    ):
                        from snodo.compiler.models import Severity

                        if Severity(result.severity) > v_obj.severity_cap:
                            original_severity = result.severity
                            result = ValidatorResult(
                                validator_id=result.validator_id,
                                severity=v_obj.severity_cap.value,
                                justification=result.justification,
                                cited_criteria=result.cited_criteria,
                                severity_original=original_severity,
                                reused=getattr(result, "reused", False),
                                cache_provenance=getattr(result, "cache_provenance", None),
                                model=getattr(result, "model", None),
                            )
                            cap_originals[result.validator_id] = original_severity
                            if audit_log is not None:
                                _cap_data = {
                                    "validator_id": result.validator_id,
                                    "original": original_severity,
                                    "capped": result.severity,
                                }
                                if session_id:
                                    _cap_data["session_id"] = session_id
                                audit_log.append_event("severity_cap_applied", _cap_data)
                    # Report the *final* (post-cap) severity so the operator's view
                    # matches the audit record; carry the pre-cap value alongside it.
                    # The sink already swallows and reports its own failure once.
                    if verdict_sink is not None:
                        verdict_sink(vid, result)
                    results_by_id[vid] = result

    broken_test = next((results_by_id[c.validator_id] for c in validators
        if c.validator_type == "quality"
        and getattr(results_by_id.get(c.validator_id), "error", False)), None)
    failed_test = failed_test_result([results_by_id[c.validator_id] for c in validators
        if c.validator_type == "quality" and c.validator_id in results_by_id])

    for v in deferred_after_tests:
        if (
            getattr(reg.lookup(v.validator_type), "skip_on_failed_tests", False)
            and failed_test is not None
        ):
            reason = " ".join(str(getattr(failed_test, "justification", "") or "").split())[:200]
            message = f"Post-test check not started: test command failed ({failed_test.validator_id}: {reason})"
            if progress_sink is not None:
                progress_sink(f"    {v.validator_id}: skipped ({message})")
            results_by_id[v.validator_id] = ValidatorResult(
                validator_id=v.validator_id, severity="pass", skipped=True,
                justification="Not started: the quality gate failed.")
            continue
        if broken_test is not None:
            reason = " ".join(str(getattr(broken_test, "justification", "") or "").split())[:200]
            message = f"Acceptance check not started: test command ended with an operational error ({broken_test.validator_id}: {reason})"
            if progress_sink is not None:
                progress_sink(f"    {v.validator_id}: skipped ({message})")
            results_by_id[v.validator_id] = ValidatorResult(
                validator_id=v.validator_id, severity="blocker",
                justification=message, error=True)
            continue
        ctx = copy.copy(context)
        ctx.execution_evidence = [
            result for result in results_by_id.values()
            if result.validator_id != v.validator_id
            and any(candidate.validator_id == result.validator_id
                    and candidate.validator_type == "quality"
                    for candidate in validators)
        ]
        effective_model = effective_validator_model(v)
        ctx.model = effective_model
        ctx.completion_fn = _completion_for_validator(
            ctx.completion_fn, completion_fn, effective_model, default_model, task.id
        )
        if completion_fn is not None and effective_model != default_model and ctx.completion_fn is None:
            result = _completion_binding_error(v, effective_model)
            if verdict_sink is not None:
                verdict_sink(v.validator_id, result)
            results_by_id[v.validator_id] = result
            continue
        ctx.max_tool_turns, ctx.reasoning_effort = v.max_tool_turns or _vcfg.max_tool_turns, reasoning_effort.resolve_reasoning_effort(v, getattr(_vcfg, "reasoning_effort", None))
        try:
            result = dispatch_fn(v, ctx, reg)
        except Exception as e:  # noqa: BLE001
            logger.warning("Validator %s failed outside the dispatch boundary: %s: %s", v.validator_id, type(e).__name__, e, exc_info=True)
            result = ValidatorResult(validator_id=v.validator_id, severity="blocker", justification=f"Validator error ({type(e).__name__}): {e}", error=True, model=effective_model)
        result = _with_model(result, effective_model)
        if result is not None:
            if (
                v.severity_cap is not None
                and not getattr(result, "error", False)
                and result.severity is not None
            ):
                from snodo.compiler.models import Severity

                if Severity(result.severity) > v.severity_cap:
                    original_severity = result.severity
                    result = ValidatorResult(
                        validator_id=result.validator_id,
                        severity=v.severity_cap.value,
                        justification=result.justification,
                        cited_criteria=result.cited_criteria,
                        severity_original=original_severity,
                        reused=getattr(result, "reused", False),
                        cache_provenance=getattr(result, "cache_provenance", None),
                        model=getattr(result, "model", None),
                    )
                    cap_originals[result.validator_id] = original_severity
            if verdict_sink is not None:
                verdict_sink(v.validator_id, result)
            results_by_id[v.validator_id] = result

    results = [results_by_id[v.validator_id] for v in validators]
    if phase == "post_execute" and base_ref:
        from snodo.validators.coverage_accountability import coverage_findings

        findings = coverage_findings(
            base_ref=base_ref,
            head_ref="HEAD",
            task_spec=task.root_spec or task.spec,
            working_directory=context.working_directory,
        )
        results.extend(findings)
    return results, cap_originals


def resolve_model_for_role(config: dict, role: str, fallback: str) -> str:
    """Resolve the LLM model for a given role from snodo config.

    Roles: ``validator``, ``classifier``, or any key under ``llm``.
    Falls back to top-level ``model``, then *fallback*.
    """
    return (
        config.get("llm", {}).get(role, {}).get("model")
        or config.get("llm", {}).get(f"{role}_llm", {}).get("model")
        or config.get("model")
        or fallback
    )


def build_completion_fn(model: str, base_fn: Any) -> Any:
    """Bind *base_fn* to *model*'s routing name and resolved credentials.

    THE single home of the completion-binding rule: the name bound to a
    completion must be litellm's routing name, and its api_base (and api_key)
    must be resolved alongside it from the configured name. Every call site —
    the engine loop, the validator runner, and the MCP server — reaches the
    rule here; there is deliberately no second implementation.

    A provider block named for itself ("ocgo/...") is not a provider litellm
    knows, so binding the raw configured name makes every call through this
    partial fail with "LLM Provider NOT provided" unless the caller happens to
    override it. api_base and api_key are resolved from the CONFIGURED name,
    which is the key the provider block is stored under.

    The api_key is bound directly to avoid credential collision when multiple
    OpenAI-compatible providers exist in one run (#237). Call sites pass the
    configured name through ``_configured_model`` (for task-scoped headers)
    and never a ``model`` kwarg, which would override this binding without its
    api_base.
    """
    import functools

    from snodo.config import ConfigManager

    kwargs: Dict[str, Any] = {"model": ConfigManager.resolve_litellm_model(model)}
    api_base = ConfigManager.resolve_api_base(model)
    if api_base:
        kwargs["api_base"] = api_base

    api_key = ConfigManager().get_key_for_model(model)
    if api_key:
        kwargs["api_key"] = api_key

    return functools.partial(base_fn, **kwargs)


def resolve_validator_completion() -> Tuple[Any, str, Any]:
    """Resolve (completion_fn, validator_model, validator_config) for validators.

    Mirrors the engine's GraphBuilder resolution but without a coder: the base
    completion function is ``litellm.completion``.  Raises on config errors so
    the caller can surface ``validator_error`` (not a stub pass).
    """
    from litellm import completion as litellm_completion

    from snodo.config import ConfigManager
    from snodo.infrastructure.config import load_llm_config

    config = ConfigManager().load()
    validator_model = resolve_model_for_role(config, "validator", DEFAULT_MODEL)
    validator_config = load_llm_config().validator

    completion_fn = build_completion_fn(validator_model, litellm_completion)

    return completion_fn, validator_model, validator_config


def classify_outcome(results: List[ValidatorResult], decision: Any) -> str:
    """Map (validator results, policy decision) to one of the four validation
    statuses (ADR 015):

    ``pass`` | ``escalate`` | ``blocker`` | ``validator_error``
    """
    from snodo.engine.policy import PolicyAction

    if decision.action in (PolicyAction.PROCEED, PolicyAction.PROCEED_WITH_LOG):
        return "pass"
    if decision.action == PolicyAction.ESCALATE:
        return "escalate"
    # HALT — fail closed; distinguish validator errors from genuine blockers.
    if any(getattr(r, "error", False) for r in results):
        return "validator_error"
    return "blocker"
