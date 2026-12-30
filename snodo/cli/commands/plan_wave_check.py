"""Wave-scoped pre-execute validation for plan execution.

FILE: snodo/cli/commands/plan_wave_check.py

A wave check that could not be made is not an objection to the work.  An
operational fault (provider limit, connection error, empty reply, unreadable
config) raises ``WaveCheckFault`` so the plan layer records the wave tasks as
``errored``; a genuine validator objection raises ``WaveCheckBlocked`` and
keeps the existing blocked outcome.  When a wave carries both, the objection
wins.
"""

import sys


class WaveCheckBlocked(RuntimeError):
    """The wave check reached a genuine objection."""


class WaveCheckFault(RuntimeError):
    """The wave check could not be made because of an operational fault."""


def _detail_lines(results) -> str:
    return "\n".join(
        f"  {result.validator_id}: {result.justification[:300]}"
        for result in results
    )


def _evaluate_wave_validators(protocol, mode_id: str, wave_id, specs: list, mock: bool = False) -> dict:
    """Evaluate wave-scoped pre-execute validators before task dispatch."""
    from snodo.core.interfaces import Task
    from snodo.engine.policy import PolicyAction, PolicyEvaluator
    from snodo.engine.validators import ValidatorRunner
    from snodo.infrastructure.config import load_llm_config
    from snodo.validators.runner import resolve_validator_completion

    mode = protocol.get_mode(mode_id)
    if mode is None:
        return {}
    validators = [
        protocol.get_validator(vid)
        for vid in mode.validators
    ]
    validators = [
        v for v in validators
        if v is not None and v.scope == "wave" and v.evaluation_phase == "pre_execute"
    ]
    if not validators:
        return {}

    if mock:
        # --mock runs every task validator against the mock completion; the
        # wave-scoped judge must not be the one call that reaches a real model.
        from snodo.coders.mock import mock_completion_fn
        from snodo.infrastructure.config import load_llm_config as _load_llm_config
        completion_fn, model, validator_config = mock_completion_fn, "mock", _load_llm_config().validator
    else:
        completion_fn, model, validator_config = resolve_validator_completion()
    runner = ValidatorRunner(
        protocol=protocol,
        completion_fn=completion_fn,
        default_model=model,
        validator_config=validator_config or load_llm_config().validator,
        audit_log=None,
        workspace_mcp=None,
        git_mcp=None,
        session_manager=None,
    )
    wave_task = Task(
        id=f"wave:{wave_id}",
        spec="\n\n".join(f"Task {i + 1}: {spec}" for i, spec in enumerate(specs)),
        wave_id=str(wave_id),
    )
    results = runner.run(
        wave_task,
        validators,
        None,
        current_mode=mode_id,
        phase="pre_execute",
        progress_cb=lambda message: print(message, file=sys.stderr, flush=True),
    )
    decision = PolicyEvaluator().evaluate(
        results,
        protocol.disagreement_policy,
        "pre_execute",
        task_ref=wave_task.id,
    )
    if decision.action == PolicyAction.HALT:
        errors = [result for result in results if getattr(result, "error", False)]
        blockers = [
            result for result in results
            if result.severity == "blocker" and not getattr(result, "error", False)
        ]
        if blockers:
            # A genuine objection wins over any operational fault in the same
            # wave: the operator must see the objection, not a provider fault.
            reason = f"{len(blockers)} blocker(s) present"
            details = _detail_lines(blockers)
            if details:
                reason = f"{reason}\n{details}"
            raise WaveCheckBlocked(
                f"Wave {wave_id} blocked by wave-scoped validators: {reason}"
            )
        if errors:
            reason = f"{decision.justification}"
            details = _detail_lines(errors)
            if details:
                reason = f"{reason}\n{details}"
            raise WaveCheckFault(reason)
        reason = f"{decision.justification}"
        raise WaveCheckBlocked(
            f"Wave {wave_id} blocked by wave-scoped validators: {reason}"
        )
    return {result.validator_id: result.model_dump() for result in results}
