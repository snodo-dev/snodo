"""LLM usage + cost tracking via litellm CustomLogger.

FILE: snodo/infrastructure/usage_tracker.py

Captures per-call token usage, cost, timing, and correlation
(job_id/task_id/role) from litellm's log_success_event callback, plus the
model the provider reported serving beside the one requested
(see snodo.infrastructure.model_provenance).
Persists records to job state.json keyed by job_id.
"""

import logging
import os
import time
import uuid
from pathlib import Path
from typing import Optional

from litellm import CustomLogger

from snodo.infrastructure import telemetry
from snodo.infrastructure.inflight_calls import (
    begin_call, end_call, job_dir_for, task_dir_for,
)

_logger = logging.getLogger(__name__)

_TELEMETRY_TOKENS = "snodo.usage.tokens"
_TELEMETRY_COST_PROVIDER = "snodo.usage.cost.provider"
_TELEMETRY_COST_ESTIMATE = "snodo.usage.cost.estimate"
_TELEMETRY_DURATION = "snodo.usage.duration"
_TELEMETRY_CALLS = "snodo.usage.calls"
_TELEMETRY_CALL_LOG = "usage.record"

_TOKEN_FIELDS = (
    ("input", "input_tokens", "prompt_tokens"),
    ("output", "output_tokens", "completion_tokens"),
    ("cache_read", "cache_read_tokens", None),
    ("cache_write", "cache_write_tokens", None),
    ("reasoning", "reasoning_tokens", None),
    ("total", "total_tokens", None),
)

_LOG_TEXT_FIELDS = (
    "model",
    "served_model",
    "provider",
    "outcome",
    "error_class",
    "cost_source",
    "source",
    "coder",
)

_LOG_NUMBER_FIELDS = (
    "input_tokens",
    "output_tokens",
    "prompt_tokens",
    "completion_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "total_tokens",
    "cost",
    "duration_ms",
    "timeout_seconds",
)


def _merged_metadata(kwargs) -> dict:
    if not isinstance(kwargs, dict):
        return {}
    meta_top = kwargs.get("metadata", {}) or {}
    params = kwargs.get("litellm_params", {})
    meta_params = params.get("metadata", {}) if isinstance(params, dict) else {}
    return {**(meta_top or {}), **(meta_params or {})}


def _inflight_job_dir(meta) -> object:
    job_id = os.environ.get("SNODO_JOB_ID") or meta.get("job_id")
    if isinstance(job_id, str) and job_id and job_id != "unknown":
        job_dir = job_dir_for(job_id)
        if job_dir is not None:
            return job_dir
    task_id = meta.get("task_id")
    if isinstance(task_id, str) and task_id and task_id != "unknown":
        return task_dir_for(task_id)
    return None


def with_inflight_call(completion, kwargs):
    """Run one completion with a fresh call id, ending it on any exception.

    The unique id keeps abandoned or retried attempts apart. end_call also
    tombstones the id so a late callback or internal retry cannot re-enter it.
    """
    attempt_kwargs = {**kwargs, "litellm_call_id": uuid.uuid4().hex}
    try:
        return completion(attempt_kwargs)
    except BaseException:
        try:
            job_dir = _inflight_job_dir(_merged_metadata(attempt_kwargs))
            if job_dir is not None:
                end_call(job_dir, attempt_kwargs["litellm_call_id"])
        except Exception as e:
            _logger.debug("Failed to end inflight call: %s", type(e).__name__)
        raise


def usage_tokens_of(response, kind: str) -> Optional[int]:
    """Extract prompt/completion token counts from a litellm response.

    Returns None when the response carries no usage or a count is absent.
    """
    try:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None
        if kind == "prompt":
            value = getattr(usage, "prompt_tokens", None)
        else:
            value = getattr(usage, "completion_tokens", None)
        return int(value) if value is not None else None
    except Exception:
        return None


class UsageTracker(CustomLogger):
    """litellm CustomLogger — captures usage, cost, timing per completion.

    Instantiated once at module level in coders/litellm.py:28.
    litellm calls log_success_event on every completion() return.
    """

    def __init__(self):
        super().__init__()
        self._calls: list[dict] = []

    def log_pre_api_call(self, model, messages, kwargs):
        """litellm callback — mark a call in-flight until its end event."""
        try:
            if not isinstance(kwargs, dict):
                return
            call_id = kwargs.get("litellm_call_id")
            if not isinstance(call_id, str) or not call_id.strip():
                return
            meta = _merged_metadata(kwargs)
            job_dir = _inflight_job_dir(meta)
            if job_dir is None:
                return
            task_id = meta.get("task_id")
            role = meta.get("role")
            model_name = kwargs.get("model")
            if not isinstance(role, str) or not role or role == "unknown":
                return
            if not isinstance(task_id, str) or not task_id or task_id == "unknown":
                return
            if not isinstance(model_name, str) or not model_name:
                return
            begin_call(job_dir, call_id, role, model_name, task_id)
        except Exception as e:
            _logger.debug("Failed to begin inflight usage call: %s", type(e).__name__)

    def _end_inflight(self, kwargs):
        try:
            if not isinstance(kwargs, dict):
                return
            call_id = kwargs.get("litellm_call_id")
            if not isinstance(call_id, str) or not call_id.strip():
                return
            meta = _merged_metadata(kwargs)
            job_dir = _inflight_job_dir(meta)
            if job_dir is None:
                return
            end_call(job_dir, call_id)
        except Exception as e:
            _logger.debug("Failed to end inflight usage call: %s", type(e).__name__)

    def log_success_event(self, kwargs, response_obj, start_time, end_time):
        """litellm callback — capture one completion record."""
        try:
            self._record(kwargs, response_obj, start_time, end_time, outcome="success")
        except Exception as e:
            _logger.debug(
                "Failed to record usage for successful call: %s", type(e).__name__
            )
        finally:
            self._end_inflight(kwargs)

    def log_failure_event(self, kwargs, response_obj, start_time, end_time):
        """litellm callback — capture failed completion attempts too."""
        try:
            # LiteLLM calls this hook with response_obj=None and puts the
            # raised error in kwargs["exception"]. Direct callers may still
            # pass the exception as response_obj.
            exception = kwargs.get("exception") if isinstance(kwargs, dict) else None
            if exception is None and isinstance(response_obj, BaseException):
                exception = response_obj
            # Some providers attach a partial response to the exception even
            # though the completion failed. Preserve any usage it reports; the
            # requested model and correlation metadata still come from kwargs.
            partial_response = getattr(exception, "response", None)
            if (
                partial_response is None
                and response_obj is not None
                and not isinstance(response_obj, BaseException)
            ):
                partial_response = response_obj
            error_class = (
                type(exception).__name__ if exception is not None else None
            )
            self._record(
                kwargs,
                partial_response,
                start_time,
                end_time,
                outcome="error",
                error_class=error_class,
            )
        except Exception as e:
            _logger.debug(
                "Failed to record usage for failed call: %s", type(e).__name__
            )
        finally:
            self._end_inflight(kwargs)

    def _record(self, kwargs, response_obj, start_time, end_time, outcome, error_class=None):
        prompt_tokens = usage_tokens_of(response_obj, "prompt")
        completion_tokens = usage_tokens_of(response_obj, "completion")
        usage = getattr(response_obj, "usage", None) if response_obj is not None else None
        cache_read_tokens = _optional_int(usage, "cache_read_input_tokens", "cached_tokens", "cache_read_tokens")
        cache_write_tokens = _optional_int(usage, "cache_creation_input_tokens", "cache_write_tokens")
        # LiteLLM's OpenAI-compatible providers may put cache counters in
        # prompt_tokens_details rather than directly on Usage.
        details = getattr(usage, "prompt_tokens_details", None) if usage is not None else None
        if cache_read_tokens is None:
            cache_read_tokens = _optional_int(details, "cached_tokens", "cache_read_tokens")
        if cache_write_tokens is None:
            cache_write_tokens = _optional_int(details, "cache_write_tokens", "cache_creation_input_tokens")

        cost = _provider_cost_of(response_obj, kwargs)

        cost_source = "provider" if cost is not None else None
        if cost is None and prompt_tokens is not None and completion_tokens is not None:
            model_name = kwargs.get("model", "") if isinstance(kwargs, dict) else ""
            try:
                from snodo.infrastructure.model_catalog import lookup as catalog_lookup
                meta = catalog_lookup(model_name)
                inp = meta.get("input_cost")
                outp = meta.get("output_cost")
                if isinstance(inp, (int, float)) and isinstance(outp, (int, float)):
                    # models.dev publishes dollars per million tokens; the
                    # litellm fallback publishes dollars per token.  The unit
                    # is carried on the lookup result so the per-token cost is
                    # never scaled by the wrong factor.
                    if meta.get("cost_unit", "per_1m") == "per_1m":
                        inp = inp / 1_000_000
                        outp = outp / 1_000_000
                    cost = (prompt_tokens * inp) + (completion_tokens * outp)
                    cost_source = "estimate"
            except Exception as e:
                _logger.debug("Catalog cost calculation failed: %s", e)

        meta: dict = {}
        if isinstance(kwargs, dict):
            meta_top = kwargs.get("metadata", {}) or {}
            meta_params = kwargs.get("litellm_params", {}).get("metadata", {}) or {}
            meta = {**meta_top, **meta_params}

        # SNODO_JOB_ID is the authoritative source for background jobs
        # (set by wrapper.py before calling cli_main). Metadata is the
        # fallback for inline runs (where no env var exists).
        job_id = os.environ.get("SNODO_JOB_ID") or meta.get("job_id", "unknown")
        task_id = meta.get("task_id", "unknown")
        role = meta.get("role", "unknown")
        model = kwargs.get("model") if isinstance(kwargs, dict) else None
        model = model or None
        llm_params = kwargs.get("litellm_params", {}) if isinstance(kwargs, dict) else {}
        provider = (kwargs.get("custom_llm_provider") or llm_params.get("custom_llm_provider")) if isinstance(llm_params, dict) else None
        provider = provider or (kwargs.get("custom_llm_provider") if isinstance(kwargs, dict) else None)
        # Provenance, not configuration: the provider's own name for what it
        # served, recorded beside the requested one. None means the provider
        # reported nothing usable — absence, never an assumed match.
        from snodo.infrastructure.model_provenance import served_model_of
        served_model = served_model_of(response_obj)

        # Handle duration_ms safely without assuming float or int
        duration_ms = None
        try:
            if hasattr(end_time, "__sub__") and hasattr(start_time, "__sub__"):
                diff = end_time - start_time
                if hasattr(diff, "total_seconds"):
                    duration_ms = round(diff.total_seconds() * 1000, 2)
                elif isinstance(diff, (int, float)):
                    duration_ms = round(float(diff) * 1000, 2)
        except Exception:
            duration_ms = None

        total_tokens = (prompt_tokens + completion_tokens
                        if prompt_tokens is not None and completion_tokens is not None else None)

        record = {
            "timestamp": time.time(),
            "model": model,
            "served_model": served_model,
            "provider": provider,
            "input_tokens": prompt_tokens,
            "output_tokens": completion_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_write_tokens": cache_write_tokens,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cost": cost,
            "cost_source": cost_source,
            "duration_ms": duration_ms,
            "outcome": outcome,
            "job_id": job_id,
            "task_id": task_id,
            "role": role,
        }
        if error_class:
            record["error_class"] = error_class

        self._calls.append(record)
        _emit_usage_telemetry(record)

        if isinstance(job_id, str) and job_id != "unknown" and job_id.startswith("j_"):
            try:
                _persist_usage(job_id, record)
            except Exception as e:
                _logger.debug("Failed to persist usage for job %s: %s", job_id, e)
        if isinstance(task_id, str) and task_id and task_id != "unknown":
            try:
                _persist_task_usage(task_id, record)
            except Exception as e:
                _logger.debug("Failed to persist usage for task %s: %s", task_id, e)


def register_usage_tracker(litellm_module) -> None:
    """Attach usage trackers to litellm success, failure and input callbacks."""
    if not getattr(litellm_module, "success_callback", None):
        litellm_module.success_callback = []
    litellm_module.success_callback.append(UsageTracker())
    if not getattr(litellm_module, "failure_callback", None):
        litellm_module.failure_callback = []
    litellm_module.failure_callback.append(UsageTracker())
    if not getattr(litellm_module, "input_callback", None):
        litellm_module.input_callback = []
    litellm_module.input_callback.append(UsageTracker())


def _telemetry_attributes(record: dict) -> dict:
    """Build the bounded metric attributes shared by every usage measurement."""
    attributes = {}
    model = record.get("model")
    if isinstance(model, str) and model.strip():
        attributes["model"] = model
    provider = record.get("provider")
    if isinstance(provider, str) and provider.strip():
        attributes["provider"] = provider
    return attributes


def _telemetry_log_fields(record: dict, job_id, task_id) -> dict:
    """Build structured log fields from a usage record, never free text."""
    fields = {}
    if job_id:
        fields["job_id"] = job_id
    if task_id:
        fields["task_id"] = task_id
    role = record.get("role")
    if isinstance(role, str) and role:
        fields["role"] = role
    for key in _LOG_TEXT_FIELDS:
        value = record.get(key)
        if isinstance(value, str) and value:
            fields[key] = value
    for key in _LOG_NUMBER_FIELDS:
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            fields[key] = value
    if record.get("timed_out") is True:
        fields["timed_out"] = True
    return fields


def _emit_usage_telemetry(record: dict, *, job_id=None, task_id=None) -> None:
    """Emit one usage record through the telemetry facade, once per record.

    Missing measurements are skipped rather than recorded as zero. Every
    telemetry failure is swallowed so usage recording is never affected.
    """
    try:
        if not telemetry.is_enabled():
            return
        attributes = _telemetry_attributes(record)

        for kind, primary, alias in _TOKEN_FIELDS:
            value = record.get(primary)
            if value is None and alias is not None:
                value = record.get(alias)
            if value is not None:
                telemetry.record_tokens(_TELEMETRY_TOKENS, value, kind, attributes)

        cost = record.get("cost")
        if cost is not None:
            cost_name = (
                _TELEMETRY_COST_ESTIMATE
                if record.get("cost_source") == "estimate"
                else _TELEMETRY_COST_PROVIDER
            )
            telemetry.record_cost(cost_name, cost, attributes)

        duration_ms = record.get("duration_ms")
        if duration_ms is not None:
            telemetry.record_duration(_TELEMETRY_DURATION, duration_ms, attributes)

        call_attributes = dict(attributes)
        outcome = record.get("outcome")
        if outcome is not None:
            call_attributes["outcome"] = outcome
        telemetry.record_counter(_TELEMETRY_CALLS, 1, call_attributes)

        resolved_job_id = job_id or record.get("job_id")
        resolved_task_id = task_id or record.get("task_id")
        telemetry.record_log(
            _TELEMETRY_CALL_LOG,
            _telemetry_log_fields(record, resolved_job_id, resolved_task_id),
        )
    except Exception as e:
        _logger.debug("Failed to emit usage telemetry: %s", type(e).__name__)


def _optional_int(obj, *names):
    if obj is None:
        return None
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def _provider_cost_of(response, kwargs):
    """Read only a cost explicitly attached to this provider response."""
    hidden = getattr(response, "_hidden_params", None) if response is not None else None
    if isinstance(hidden, dict):
        value = hidden.get("response_cost")
    else:
        value = getattr(hidden, "response_cost", None) if hidden is not None else None
    if value is None and isinstance(kwargs, dict):
        params = kwargs.get("litellm_params", {})
        if isinstance(params, dict):
            value = params.get("response_cost")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _persist_usage(job_id: str, record: dict) -> None:
    """Append a usage record to the job's state.json usage list."""
    project_root = _find_project_root()
    if not project_root:
        return
    jobs_dir = Path(project_root) / ".snodo" / "jobs"
    job_dir = jobs_dir / job_id
    if not job_dir.is_dir():
        return
    _append_usage(job_dir, record)


def _persist_task_usage(task_id: str, record: dict) -> None:
    """Append a usage record to the task's state.json usage list.

    Ad-hoc task ids (``task_...``) keep creating their task state as before.
    Other id forms (plan ticket ids such as ``1.1_example``, or a recovery
    round such as ``1.1_example_fix_1``) persist only when a task state
    already exists for them or for the ticket they belong to, so an id that
    never had a task directory cannot leave a stray one behind.
    """
    project_root = _find_project_root()
    if not project_root:
        return
    from snodo.project import _is_system_root_or_temp
    if _is_system_root_or_temp(project_root):
        return
    from snodo.infrastructure.cloud_usage import resolve_task_state_ref

    state_ref = resolve_task_state_ref(project_root, task_id, allow_create=True)
    if not state_ref:
        return
    tasks_dir = Path(project_root) / ".snodo" / "tasks"
    task_dir = tasks_dir / state_ref
    _append_usage(task_dir, record, task_id=state_ref)


def _append_usage(target_dir: Path, record: dict, task_id: str = "") -> None:
    """Safely append a usage record to target_dir/state.json."""
    try:
        from snodo.infrastructure.state import atomic_update_json

        def _update(state: dict) -> None:
            usage_list = state.get("usage", [])
            if not isinstance(usage_list, list):
                usage_list = []
            usage_list.append(record)
            state["usage"] = usage_list
            if task_id and "task_id" not in state:
                state["task_id"] = task_id

        atomic_update_json(target_dir, "state.json", _update)
    except Exception as e:
        _logger.debug("Failed to append usage tracking to %s: %s", target_dir, e)


def _find_project_root(job_id: str = "") -> str | None:
    """Resolve project root.

    Only uses explicit SNODO_PROJECT_ROOT environment variable (set for jobs and task runs).
    Usage tracking must NEVER walk up the filesystem to guess a root.
    """
    env_root = os.environ.get("SNODO_PROJECT_ROOT")
    if env_root:
        from snodo.project import _is_system_root_or_temp
        if not _is_system_root_or_temp(env_root):
            return env_root
    return None


def record_inplace_coder_run(
    coder: str,
    model: str,
    duration_ms: float,
    job_id: str = "",
    task_id: str = "",
    timed_out: bool = False,
    timeout_seconds: Optional[int] = None,
    outcome: str = "success",
    error_class: Optional[str] = None,
    usage: Optional[dict] = None,
) -> None:
    """Record a completed in-place coder execution in job/task state.json.

    In-place coders (agy, opencode-cli, opencode container) make no litellm
    calls, so the UsageTracker callback never fires for them.  Without this
    function a completed run is indistinguishable in state.json from a run
    that genuinely cost nothing.

    What is measured (and labelled as such):
    - ``duration_ms``: wall-clock duration of the subprocess / HTTP session
    - ``model``: the model the CLI reported serving the run when it reported
      one, otherwise the model string the CLI was asked to use (which may be
      ``""`` when the operator did not specify one — the tool then uses its
      own default)
    - ``requested_model``: the model string the CLI was asked to use, kept
      beside ``model`` so a mismatch can be seen
    - ``served_model``: the model the CLI reported serving, or ``None`` when
      the output carried nothing usable
    - ``provider``: the provider the CLI reported serving the run, or ``None``

    Usage supplied by a CLI adapter is recorded only for fields that adapter
    directly observed; all other usage remains null. OpenCode CLI reports its
    provider usage in JSON step-finish events. ``prompt_tokens`` and
    ``completion_tokens`` remain null because the in-place record uses the
    input/output token fields instead.

    The ``"source": "inplace_coder"`` field distinguishes this record from a
    litellm-originated one.  The ``"measured"`` list declares which fields were
    directly observed (as opposed to estimated or derived) so consumers can
    filter with confidence.  References issue #69.

    This function never raises; attribution must not crash the engine loop.
    """
    usage = usage or {}
    requested_model = model
    served_model = usage.get("served_model")
    if not isinstance(served_model, str) or not served_model.strip():
        served_model = None
    else:
        served_model = served_model.strip()
    provider = usage.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        provider = None
    else:
        provider = provider.strip()
    # The usage row names what actually served the run when the adapter
    # observed it, and falls back to the requested model otherwise.
    model = served_model or requested_model
    record: dict = {
        "timestamp": time.time(),
        "source": "inplace_coder",
        "provider": provider,
        "coder": coder,
        "role": "coder",
        "model": model,
        "requested_model": requested_model,
        "duration_ms": duration_ms,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "reasoning_tokens": usage.get("reasoning_tokens"),
        "cache_read_tokens": usage.get("cache_read_tokens"),
        "cache_write_tokens": usage.get("cache_write_tokens"),
        "cost_source": "provider" if usage.get("cost") is not None else None,
        "outcome": outcome,
        # Compatibility fields not exposed in the in-place usage contract.
        "cost": usage.get("cost"),
        "served_model": served_model,
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
        # Explicit declaration: only what is in this list was directly observed.
        "measured": (
            ["duration_ms"]
            + (["model"] if model else [])
            + [
                key
                for key, value in (
                    ("input_tokens", usage.get("input_tokens")),
                    ("output_tokens", usage.get("output_tokens")),
                    ("reasoning_tokens", usage.get("reasoning_tokens")),
                    ("cache_read_tokens", usage.get("cache_read_tokens")),
                    ("cache_write_tokens", usage.get("cache_write_tokens")),
                    ("cost", usage.get("cost")),
                    ("served_model", served_model),
                    ("provider", provider),
                )
                if value is not None
            ]
            + (["timed_out"] if timed_out else [])
        ),
    }
    if error_class:
        record["error_class"] = error_class
    if timed_out:
        record["timed_out"] = True
        if timeout_seconds is not None:
            record["timeout_seconds"] = timeout_seconds

    # Resolve job / task ids: prefer explicit arguments, fall back to job env var.
    resolved_job_id = job_id or os.environ.get("SNODO_JOB_ID") or ""
    resolved_task_id = task_id or ""
    if resolved_task_id and resolved_task_id != "unknown":
        record.setdefault("task_id", resolved_task_id)
    if resolved_job_id.startswith("j_"):
        record["job_id"] = resolved_job_id

    _emit_usage_telemetry(
        record,
        job_id=resolved_job_id or None,
        task_id=resolved_task_id or None,
    )

    if resolved_job_id.startswith("j_"):
        try:
            _persist_usage(resolved_job_id, record)
        except Exception as e:
            _logger.debug(
                "record_inplace_coder_run: failed to persist for job %s: %s",
                resolved_job_id, e,
            )

    if resolved_task_id and resolved_task_id != "unknown":
        try:
            _persist_task_usage(resolved_task_id, record)
        except Exception as e:
            _logger.debug(
                "record_inplace_coder_run: failed to persist for task %s: %s",
                resolved_task_id, e,
            )
