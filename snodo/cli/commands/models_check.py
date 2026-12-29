"""Configured model canary checks."""

import json
import logging
import re
import tempfile
from dataclasses import dataclass
from typing import Any, Callable, Optional

_logger = logging.getLogger(__name__)


def run_canary_call(model: str, completion_fn: Optional[Any] = None, role: str = "validator") -> Optional[str]:
    """Exercise the request shape the configured role actually uses."""
    import litellm
    from snodo.config import ConfigManager
    from snodo.validators.llm_provider_errors import (
        _is_gemini3_plus, _remove_rejected_parameter, call_with_unforced_tool_fallback,
    )

    if completion_fn is None:
        completion_fn = litellm.completion

    from snodo.infrastructure.config import load_llm_config
    llm_config = load_llm_config()
    kwargs = {
        "model": ConfigManager.resolve_litellm_model(model),
        "messages": [{"role": "user", "content": "Reply with OK."}],
    }
    unforced_verdict_instruction = None
    if role == "validator":
        from snodo.validators.llm_validator import LLMValidator, _UNFORCED_VERDICT_INSTRUCTION
        unforced_verdict_instruction = _UNFORCED_VERDICT_INSTRUCTION
        kwargs["messages"] = [{"role": "user", "content": "Call submit_verdict with severity pass and justification OK."}]
        kwargs["tools"] = [LLMValidator._SUBMIT_VERDICT_DEF]
        kwargs["tool_choice"] = {"type": "function", "function": {"name": "submit_verdict"}}
        kwargs["max_tokens"] = min(llm_config.validator.max_tokens, 64)
    elif role == "recon":
        from snodo.recon import _READ_ONLY_TOOLS
        kwargs["tools"] = _READ_ONLY_TOOLS
        kwargs["max_tokens"] = 64
        # Recon does not set max_tokens, temperature, or tool_choice.
    elif role == "classifier":
        classifier = llm_config.classifier
        kwargs["max_tokens"] = classifier.max_tokens
        kwargs["temperature"] = classifier.temperature
        try:
            if litellm.supports_response_format(model, {"type": "json_object"}):
                kwargs["response_format"] = {"type": "json_object"}
        except Exception as error:
            _logger.debug("Classifier response_format support probe unavailable: %s", error)
        kwargs["messages"] = [{"role": "user", "content": 'Return {"flow_type":"feature","wave_id":"new","task_summary":"OK","feature_description":"OK"} as JSON.'}]
    else:
        # The LiteLLM coder offers tools, but never requires a specific call.
        from snodo.recon import _READ_ONLY_TOOLS
        kwargs["tools"] = _READ_ONLY_TOOLS
        kwargs["parallel_tool_calls"] = True
        kwargs["max_tokens"] = min(llm_config.coder.max_tokens, 64)
    if role in ("validator", "coder") and not _is_gemini3_plus(model):
        kwargs["temperature"] = 0.0
    api_key = ConfigManager().get_key_for_model(model)
    if api_key:
        kwargs["api_key"] = api_key
    api_base = ConfigManager.resolve_api_base(model)
    if api_base:
        kwargs["api_base"] = api_base
    extra_headers = ConfigManager.resolve_extra_headers(model, task_id="model-check")
    if extra_headers:
        kwargs["extra_headers"] = extra_headers
    removed = set()

    def call(**request):
        while True:
            try:
                return completion_fn(**request)
            except Exception as error:
                parameter = _remove_rejected_parameter(error, request, removed)
                if parameter is None:
                    raise
                if role == "validator" and parameter == "tool_choice":
                    request["messages"].append({"role": "user", "content": _UNFORCED_VERDICT_INSTRUCTION})

    first_turn = None
    try:
        if role == "validator":
            first_turn = call_with_unforced_tool_fallback(
                call, kwargs, instruction=unforced_verdict_instruction,
            )
        else:
            first_turn = call(**kwargs)
    except Exception as error:
        raise RuntimeError(f"turn 1 failed: {error}") from error

    if role not in ("validator", "recon", "coder"):
        return None

    message = _completion_message(first_turn)
    tool_calls = _message_value(message, "tool_calls")
    if not tool_calls:
        return "second turn skipped (first turn returned no tool call)"

    tool_call = tool_calls[0]
    tool_call_id = _message_value(tool_call, "id") or "model-check-tool-call"
    followup = dict(kwargs)
    followup["messages"] = [
        *kwargs["messages"],
        message,
        {"role": "tool", "tool_call_id": tool_call_id, "content": "OK"},
    ]
    followup.pop("tool_choice", None)
    try:
        call(**followup)
    except Exception as error:
        raise RuntimeError(f"turn 2 failed: {error}") from error
    return None


def _message_value(message: Any, key: str) -> Any:
    if isinstance(message, dict):
        return message.get(key)
    return getattr(message, key, None)


def _completion_message(response: Any) -> Any:
    choices = _message_value(response, "choices")
    if not choices:
        return None
    return _message_value(choices[0], "message")


def _judge_opencode_cli_run(exit_code: int, stdout: str, stderr: str) -> tuple[bool, Optional[str]]:
    """Classify a finished OpenCode CLI run from its raw process output."""
    error_message = _opencode_cli_error_event(stdout)
    if error_message:
        return False, _single_line_reason(error_message)
    if exit_code == 0:
        return True, None

    stderr_tail = stderr.strip().splitlines()
    reason = stderr_tail[-1] if stderr_tail else f"OpenCode CLI exited with code {exit_code}"
    return False, _single_line_reason(reason)


def _opencode_cli_error_event(stdout: str) -> Optional[str]:
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(event, dict) and event.get("type") == "error":
            message = event.get("error", event.get("message"))
            if isinstance(message, dict):
                message = message.get("message")
            if message:
                return str(message)
    return None


def _single_line_reason(reason: str, limit: int = 200) -> str:
    # CLI output is untrusted: remove terminal control sequences before display.
    from snodo.mcp.transport import sanitize_verbose_output

    text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", reason)
    text = "".join(char for char in text if char in "\t\n\r" or ord(char) >= 32 and ord(char) != 127)
    normalized = sanitize_verbose_output(text)
    if len(normalized) > limit:
        return normalized[: limit - 3] + "..."
    return normalized


def _check_opencode_cli_model(model: str) -> str:
    """Best-effort lookup in snodo's catalog; OpenCode owns its own names."""
    from snodo.config import ConfigManager
    from snodo.cli.commands.models_cmd import _get_models

    inner = model.removeprefix("opencode-cli/")
    provider, separator, model_id = inner.partition("/")
    verify = "Verify in OpenCode with `opencode models`."
    providers = ConfigManager().get_providers()
    pc = providers.get(provider)
    if not separator or not model_id:
        return f"No provider/model pair to look up; {verify}"
    if pc is None or not ConfigManager().provider_key_available(provider):
        return f"Provider '{provider}' is not configured in snodo; {verify}"
    try:
        models = _get_models(provider, pc, force_refresh=True)
    except Exception:
        return f"Could not query snodo provider '{provider}' (best-effort); {verify}"
    found = any(item.get("id") == model_id or item.get("full_string") == inner for item in models)
    outcome = "FOUND" if found else "NOT FOUND"
    return f"{outcome} in snodo's {provider} model list (best-effort; provider names may differ); {verify}"


def _subprocess_coder_for_model(model: str) -> Optional[str]:
    """Return the subprocess adapter named by *model*, if it has one."""
    from snodo.coders import CODER_REGISTRY
    from snodo.coders.subprocess_adapter import SubprocessCoderAdapter

    for coder_name, adapter_cls in CODER_REGISTRY.items():
        if issubclass(adapter_cls, SubprocessCoderAdapter) and any(
            model.startswith(prefix) for prefix in adapter_cls.model_prefixes()
        ):
            return coder_name
    return None


@dataclass(frozen=True)
class ModelCheckResult:
    """One configured model's check outcome.

    ``answered`` is True for yes, False for no, and None when the check is not
    checkable.
    """

    role: str
    model: str
    answered: Optional[bool]
    reason: str

    @property
    def name(self) -> str:
        return self.model


@dataclass(frozen=True)
class JevModelCheckResult(ModelCheckResult):
    """The Jev model selector's check outcome."""

    activities: tuple[str, ...] = ()


def _redact_key_material(reason: Any, model: Optional[str] = None) -> str:
    """Remove credential-shaped text and the model's configured key from a reason."""
    from snodo.mcp.transport import _SECRET_VALUE_RES

    text = str(reason or "")
    for pattern in _SECRET_VALUE_RES:
        text = pattern.sub("[redacted]", text)
    text = re.sub(
        r"(?i)((?:authorization|cf-access-client-(?:id|secret)|api[_-]?key|"
        r"client[_-]?(?:id|secret)|tunnel[_-]?token)\s*[:=]\s*)([^,\s]+)",
        r"\1[redacted]",
        text,
    )
    if model:
        try:
            from snodo.config import ConfigManager

            key = ConfigManager().get_key_for_model(model)
        except Exception:
            key = None
        if isinstance(key, str) and key:
            text = text.replace(key, "[redacted]")
    return text


def collect_model_check_results(
    configured_models: Callable[[], list[tuple[str, str]]],
    canary_call: Callable[..., None],
) -> list[ModelCheckResult]:
    """Run configured model checks and return their outcomes without printing."""
    from snodo.coders.availability import check_coder_available

    results: list[ModelCheckResult] = []
    for role, model in configured_models():
        coder_name = _subprocess_coder_for_model(model)
        if coder_name is not None:
            missing = check_coder_available(coder_name)
            if missing:
                binary, remediation = missing
                results.append(ModelCheckResult(
                    role, model, False,
                    f"{coder_name} binary {binary!r} is unavailable: {remediation}",
                ))
            else:
                if coder_name == "opencode-cli":
                    from snodo.coders.opencode_cli_adapter import OpenCodeCLIAdapter
                    from snodo.coders.base import CoderTimeoutError, CoderUnavailableError

                    try:
                        with tempfile.TemporaryDirectory(prefix="snodo-model-check-") as directory:
                            adapter = OpenCodeCLIAdapter(model=model, workspace=directory, timeout_seconds=20)
                            run = adapter.run_prompt("Reply with OK.", directory, timeout_seconds=20)
                        healthy, reason = _judge_opencode_cli_run(
                            run.returncode, run.stdout or "", run.stderr or "",
                        )
                    except (CoderTimeoutError, CoderUnavailableError, ValueError) as error:
                        healthy, reason = False, _single_line_reason(str(error))
                    except Exception as error:
                        healthy, reason = False, _single_line_reason(str(error))
                    if not healthy:
                        hint = _check_opencode_cli_model(model)
                        if hint:
                            reason = f"{reason}; {hint}" if reason else hint
                        reason = _redact_key_material(reason, model)
                    results.append(ModelCheckResult(role, model, healthy, reason or ""))
                    continue
                results.append(ModelCheckResult(
                    role, model, None,
                    f"{coder_name} uses a subprocess; provider canary not applicable",
                ))
            continue
        from snodo.config import ConfigManager
        manager = ConfigManager()
        provider = manager._provider_for_model(model)
        oauth_provider = bool(provider and manager.provider_uses_oauth(provider))
        reauth_message = None
        if oauth_provider:
            from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state
            reauth_message = (
                f"ChatGPT sign-in is required; run `snodo models --provider "
                f"{provider} --authenticate` again."
            )
            if chatgpt_sign_in_state() is None:
                results.append(ModelCheckResult(role, model, False, reauth_message))
                continue
        try:
            canary_detail = canary_call(model, role=role)
        except Exception as error:
            reason = _redact_key_material(error, model)
            results.append(ModelCheckResult(role, model, False, reason))
        else:
            from snodo.config import ConfigManager
            resolved = ConfigManager.resolve_litellm_model(model)
            details = [f"LiteLLM model: {resolved}"] if resolved != model else []
            if canary_detail:
                details.append(canary_detail)
            detail = "; ".join(details)
            results.append(ModelCheckResult(role, model, True, detail))

    jev_result = _check_jev_selection()
    if jev_result is not None:
        healthy, activities, reason = jev_result
        results.append(JevModelCheckResult(
            "jev", "Jev model selector", healthy, reason or "",
            tuple(activities or ()),
        ))
    return results


def _print_model_check_result(result: ModelCheckResult) -> None:
    if result.answered:
        suffix = f" — {result.reason}" if result.reason else ""
        print(f"  OK       {result.model} ({result.role}){suffix}")
    elif result.answered is None:
        print(f"  NOT CHECKABLE {result.model} ({result.role}): {result.reason}")
    else:
        print(f"  FAILED   {result.model} ({result.role}): {result.reason}")


def _print_jev_check_result(result: JevModelCheckResult) -> None:
    label = ", ".join(result.activities) if result.activities else "no activities"
    candidate_details = []
    for activity in ("validators", "coder", "recon"):
        if activity not in result.activities:
            continue
        candidates, without_notes = _jev_activity_candidates(activity)
        if activity == "coder":
            candidate_label = ", ".join(candidates) if candidates else "none"
            selection_status = (
                "will run" if len(candidates) >= 2
                else "will be skipped (fewer than two distinct candidates)"
            )
            candidate_details.append(
                f"coder candidates: {candidate_label}; coder selection {selection_status}"
            )
        if without_notes:
            candidate_details.append(
                f"{activity} candidates without notes: {', '.join(without_notes)}"
            )
    coder_detail = f"; {'; '.join(candidate_details)}" if candidate_details else ""
    if result.answered:
        answered = f" — {result.reason}" if result.reason else ""
        print(f"  OK       Jev model selector ({label}){answered}{coder_detail}")
    elif result.answered is None:
        print(f"  NOT CHECKABLE Jev model selector ({label}): {result.reason}{coder_detail}")
    else:
        print(f"  FAILED   Jev model selector ({label}): {result.reason}{coder_detail}")


def check_configured_models(
    configured_models: Callable[[], list[tuple[str, str]]],
    canary_call: Callable[..., None],
) -> int:
    """Check provider models and classify subprocess models honestly."""
    results = collect_model_check_results(configured_models, canary_call)
    model_results = [result for result in results if not isinstance(result, JevModelCheckResult)]
    jev_result = next(
        (result for result in results if isinstance(result, JevModelCheckResult)), None,
    )
    if not model_results and (
        jev_result is None
        or (jev_result.answered is None and "not enabled" in (jev_result.reason or ""))
    ):
        print("No models configured.")
        return 0

    print("Configured model check:")
    for result in results:
        if isinstance(result, JevModelCheckResult):
            _print_jev_check_result(result)
        else:
            _print_model_check_result(result)
    return 1 if any(result.answered is False for result in results) else 0


def _jev_activity_candidates(activity: str):
    """Return configured candidates and those lacking explicit notes, best-effort."""
    try:
        from snodo.infrastructure.config import load_llm_config

        config = getattr(load_llm_config(), {"validators": "validator"}.get(activity, activity))
        candidates = list(dict.fromkeys(config.model_names()))
        notes = config.model_notes() if hasattr(config, "model_notes") else {}
        return candidates, [model for model in candidates if not notes.get(model, "").strip()]
    except Exception as error:
        _logger.warning("Could not read %s model candidates for Jev check: %s", activity, error)
        return [], []


def _jev_coder_candidates():
    """Return distinct configured coder models without making check fail."""
    return _jev_activity_candidates("coder")[0]


def _check_jev_selection():
    """Exercise Jev or report the effective selection state neutrally."""
    from pathlib import Path
    from snodo.infrastructure.paths import resolve_project_root
    from snodo.model_selection_config import resolve_model_selection

    root = resolve_project_root()
    selection, invalid_reason = resolve_model_selection(Path(root or Path.cwd()))
    if invalid_reason:
        return None, [], _redact_key_material(f"model_selection in user config is invalid: {invalid_reason}")
    if not selection or selection.selector != "jev":
        return None, [], "Jev is not enabled; set model_selection in your user config to enable it"
    activities = list(selection.applied_to or [])
    try:
        from snodo_validator_tool_jev.selector import choose_model
    except ImportError:
        return None, activities, "Install the optional Jev package: pip install snodo-validator-tool-jev"
    options = {}
    selection_model = getattr(selection, "model", None)
    if selection_model:
        options["provider_model"] = selection_model
    try:
        choice = choose_model(
            ["openai/gpt-4o-mini", "anthropic/claude-3-haiku"],
            selection.objective,
            "Choose the best candidate for a brief harmless model-selection connectivity check.",
            **options,
        )
    except Exception:
        return False, activities, _redact_key_material(
            "Jev chooser call failed; check the configured endpoint and credentials", selection_model,
        )
    if choice.decided_by == "jev":
        answered = (
            f"answered by {selection.model}"
            if getattr(selection, "model", None) else None
        )
        return True, activities, answered
    return False, activities, _redact_key_material(_single_line_reason(choice.reason), selection_model)
