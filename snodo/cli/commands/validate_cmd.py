"""Validate command — run a phase's validators and return the structured result.

FILE: snodo/cli/commands/validate_cmd.py

The machine-interface entry point for validation (ADR 022).  It runs the same
shared validator runner the engine and the MCP server use, evaluates the
disagreement policy, and returns the validation-outcome result as JSON with an
exit code a caller can branch on — without running a coder.  The engine's
canonical vocabulary is five; `environment_error` is an execution halt and,
because this command never invokes a coder, is not one of its outcomes (ADR 015).

The JSON shape mirrors the engine's halt payload: ``status`` (one of pass /
escalate / blocker / validator_error), ``results`` (per-validator verdicts),
and ``policy_decision``.  Exit codes: pass=0, blocker=1, escalate=2,
validator_error=3, internal_error=4.
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import typer

from snodo.cli.commands import load_protocol


def register(app: typer.Typer) -> None:
    """Register top-level CLI commands onto app (called by discovery loop)."""

    @app.command()
    def validate(
        task_spec: str = typer.Argument("", help="Task spec to validate (omit with --base/--head or --pr)"),
        phase: str = typer.Option(
            "pre_execute", "--phase", help="Validation phase (pre_execute or post_execute)",
        ),
        protocol: str = typer.Option(
            ".snodo/protocol.yml", "--protocol", help="Path to protocol file",
        ),
        mode: Optional[str] = typer.Option(
            None, "--mode", help="Mode to validate in (default: active mode)",
        ),
        validator: Optional[str] = typer.Option(None, "--validator", help="Run only this validator id"),
        model: Optional[str] = typer.Option(None, "--model", help="Override validator model (provider/model)"),
        json: bool = typer.Option(True, "--json/--no-json", help="Emit machine-readable JSON"),
        base: Optional[str] = typer.Option(None, "--base", help="Base git ref for change validation"),
        head: Optional[str] = typer.Option(None, "--head", help="Head git ref for change validation"),
        pr: Optional[int] = typer.Option(None, "--pr", help="Pull/merge request number (resolved by provider)"),
    ):
        """Run a phase's validators and return the structured result."""
        if base or head or pr is not None:
            from snodo.cli.commands.validate_changes import validate_changes
            return validate_changes(
                task_spec=task_spec, phase=phase, protocol=protocol, mode=mode,
                json_output=json, base=base, head=head, change_request=pr,
                validator=validator, model=model,
            )
        args = SimpleNamespace(
            task_spec=task_spec, phase=phase, protocol=protocol, mode=mode, json=json,
            validator=validator, model=model,
        )
        return validate_command(args)


def validate_command(args) -> int:
    """Run validators for a phase and return the validation-outcome result."""
    from snodo.cli.json_output import (
        emit_json, emit_error, schema_name, OUTCOME_EXIT_CODES, EXIT_INTERNAL_ERROR,
    )
    from snodo.infrastructure.paths import resolve_project_root

    json_out = getattr(args, "json", True)
    task_spec = getattr(args, "task_spec", "")
    phase = getattr(args, "phase", "pre_execute")

    if not task_spec:
        if json_out:
            return emit_error("validate", "task_spec required", EXIT_INTERNAL_ERROR)
        print("Error: task spec required", file=sys.stderr)
        return EXIT_INTERNAL_ERROR

    project_root = resolve_project_root()
    if project_root is None:
        if json_out:
            return emit_error("validate", "Not inside a snodo project.", EXIT_INTERNAL_ERROR)
        print("Error: Not inside a snodo project.", file=sys.stderr)
        return EXIT_INTERNAL_ERROR

    protocol_path = Path(getattr(args, "protocol", ".snodo/protocol.yml"))
    if not protocol_path.is_absolute():
        protocol_path = Path(project_root) / protocol_path
    protocol = load_protocol(protocol_path)
    if protocol is None:
        if json_out:
            return emit_error("validate", f"Could not load protocol: {protocol_path}", EXIT_INTERNAL_ERROR)
        return EXIT_INTERNAL_ERROR

    # Resolve the mode: explicit --mode, else the active mode, else initial.
    mode_id = getattr(args, "mode", None)
    if not mode_id:
        from snodo.infrastructure.state import read_state
        state = read_state(project_root)
        mode_id = state.current_mode or protocol.initial_mode

    from snodo.validators.runner import (
        classify_outcome,
        resolve_validator_completion,
        resolve_validators,
        run_validators,
    )
    from snodo.engine.policy import policy_decision_to_dict
    from snodo.tools.workspace import WorkspaceMCP
    from snodo.tools.git import GitMCP

    mode, validators = resolve_validators(protocol, mode_id, phase)
    if mode is None:
        if json_out:
            return emit_error("validate", f"Unknown mode: {mode_id}", EXIT_INTERNAL_ERROR)
        print(f"Error: Unknown mode: {mode_id}", file=sys.stderr)
        return EXIT_INTERNAL_ERROR

    all_validators = list(validators)
    skipped_for_change = []
    if getattr(args, "judging_change", False):
        skipped_for_change = [
            v for v in all_validators if bool(getattr(v, "judges_spec", False))
        ]
        validators = [
            v for v in all_validators if not bool(getattr(v, "judges_spec", False))
        ]
    skipped_sentence = _skipped_sentence(skipped_for_change)

    validator_id = getattr(args, "validator", None)
    if validator_id:
        available = [v.validator_id for v in all_validators]
        if validator_id in [v.validator_id for v in skipped_for_change]:
            validators = []
        else:
            selected = [v for v in validators if v.validator_id == validator_id]
            if not selected:
                message = f"Unknown validator '{validator_id}' for mode '{mode_id}' and phase '{phase}'. Available: {', '.join(available)}"
                if json_out:
                    return emit_error("validate", message, EXIT_INTERNAL_ERROR)
                print(f"Error: {message}", file=sys.stderr)
                return EXIT_INTERNAL_ERROR
            validators = selected

    if not validators:
        message = f"No {phase} validators for mode '{mode_id}'."
        if skipped_sentence:
            message = f"{message} {skipped_sentence}"
        if json_out:
            return emit_error("validate", message, EXIT_INTERNAL_ERROR)
        print(message, file=sys.stderr)
        return EXIT_INTERNAL_ERROR

    # Resolve the validator LLM. Failure → validator_error (not a pass).
    try:
        completion_fn, validator_model, validator_config = resolve_validator_completion()
        model_override = getattr(args, "model", None)
        if model_override:
            from snodo.validators.runner import build_completion_fn
            from litellm import completion as litellm_completion

            completion_fn = build_completion_fn(model_override, litellm_completion)
            validator_model = model_override
            # CLI override is authoritative over protocol pins and configured defaults.
            validators = [v.model_copy(update={"model": model_override}) for v in validators]
    except Exception as e:  # noqa: BLE001
        if json_out:
            error_payload = {
                "schema": schema_name("validate"),
                "ok": True,
                "status": "validator_error",
                "task_id": "",
                "phase": phase,
                "mode": mode_id,
                "results": [{
                    "validator_id": "config",
                    "severity": "blocker",
                    "justification": f"Could not resolve validator LLM: {e}",
                }],
                "policy_decision": None,
                "instruction": "Could not resolve validator LLM — retry or inspect logs.",
            }
            if skipped_sentence:
                error_payload["skipped_validators"] = skipped_sentence
            return emit_json(error_payload, OUTCOME_EXIT_CODES["validator_error"])
        print(f"Error: Could not resolve validator LLM: {e}", file=sys.stderr)
        return OUTCOME_EXIT_CODES["validator_error"]

    from snodo.core.interfaces import Task, result_record
    from snodo.paths import derive_task_id

    task = Task(id=derive_task_id(task_spec), spec=task_spec)

    workspace = WorkspaceMCP(project_root)
    git = GitMCP(project_root)

    progress_callback = None
    if not json_out:
        selected_models = {
            validator.validator_id: validator.model or validator_model
            for validator in validators
        }

        def progress_callback(message: str) -> None:
            """Show only validator lifecycle and model-selection progress."""
            stripped = message.strip()
            if ": model selected " in stripped:
                validator_id, detail = stripped.split(": model selected ", 1)
                model = detail.split(" (decided_by=", 1)[0]
                selected_models[validator_id] = model
                print(message, file=sys.stderr, flush=True)
            elif stripped.endswith(": started"):
                validator_id = stripped.split(": started", 1)[0].strip()
                model = selected_models.get(validator_id, validator_model)
                print(f"    {validator_id}: started (model {model})", file=sys.stderr, flush=True)
            elif stripped.endswith(": finished"):
                print(message, file=sys.stderr, flush=True)

    results, _ = run_validators(
        protocol=protocol,
        validators=validators,
        task=task,
        phase=phase,
        completion_fn=completion_fn,
        default_model=validator_model,
        validator_config=validator_config,
        workspace_mcp=workspace,
        git_mcp=git,
        current_mode=mode_id,
        session_id="",
        audit_log=None,
        **({"progress_cb": progress_callback} if progress_callback is not None else {}),
        # A validate invocation is a fresh judgement; never read or write verdict cache.
    )

    from snodo.engine.policy import PolicyEvaluator
    decision = PolicyEvaluator().evaluate(
        results, protocol.disagreement_policy, "pre_execute", task_ref=task.id,
    )
    status = classify_outcome(results, decision)

    serialized = [result_record(r) for r in results]

    payload = {
        "schema": schema_name("validate"),
        "ok": True,
        "status": status,
        "task_id": task.id,
        "phase": phase,
        "mode": mode_id,
        "results": serialized,
        "policy_decision": policy_decision_to_dict(decision),
        "instruction": _instruction(status, results),
    }
    if skipped_sentence:
        payload["skipped_validators"] = skipped_sentence

    if json_out:
        return emit_json(payload, OUTCOME_EXIT_CODES.get(status, EXIT_INTERNAL_ERROR))

    # Human output: a compact summary of the same result.
    print(f"Validation ({phase}, mode={mode_id}): {status}")
    if skipped_sentence:
        print(skipped_sentence)
    for r in serialized:
        print(f"  {r['validator_id']} [{r['severity']}]: {r['justification']}")
    return OUTCOME_EXIT_CODES.get(status, EXIT_INTERNAL_ERROR)


def _skipped_sentence(skipped: List[Any]) -> str:
    """Return one plain sentence naming checks left out when judging a change."""
    if not skipped:
        return ""
    names = ", ".join(v.validator_id for v in skipped)
    if len(skipped) == 1:
        return (
            f"{names} was left out because it judges the ticket text, "
            f"and a finished change has no ticket text."
        )
    return (
        f"{names} were left out because they judge the ticket text, "
        f"and a finished change has no ticket text."
    )


def _instruction(status: str, results: Optional[List[Any]] = None) -> str:
    """Return the follow-up instruction for a validation outcome."""
    if status == "pass":
        return "Validation passed. The task may proceed to execution."
    if status == "escalate":
        return "Human review required. Run: snodo authorize <task_id>."
    if status == "blocker":
        return "Blockers present. Fix the code and re-validate; if exhausted, revise the spec."
    if status == "validator_error":
        return "A validator failed to produce a verdict. Retry or inspect logs."
    return ""
