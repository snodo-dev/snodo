"""Opt-in OpenTelemetry facade for Snodo processes.

FILE: snodo/infrastructure/telemetry.py

The foundation layer exposes one small, dependency-free facade that other
layers call to emit metrics and structured log records. Nothing is imported
from OpenTelemetry and no exporter, thread or network connection exists unless
a process calls :func:`init_telemetry` with a role *and*
``OTEL_EXPORTER_OTLP_ENDPOINT`` is set in the environment *and* the optional
``telemetry`` extra is installed. In every other case each public function is
an immediate no-op.

Callers pass plain Python values only; no OpenTelemetry type crosses this
boundary. Exports are push-based over OTLP using the standard OpenTelemetry
environment variables (headers, protocol, timeouts). The endpoint itself is
read solely by the OpenTelemetry exporter from that environment.

Metric attributes are deliberately bounded: only the keys in
:data:`ALLOWED_ATTRIBUTE_VALUES` become attributes, and only their documented
values survive; anything else becomes ``"other"``. Identifiers, paths,
descriptions, error text and justifications are therefore never metric
attributes. They may still be passed as fields of a structured log record.

Missing measurements stay missing: a ``None`` value is never recorded (and
certainly not converted to zero).
"""

from __future__ import annotations

import atexit
import json
import logging
import math
import os
import threading
from collections.abc import Mapping
from typing import Any

_debug_logger = logging.getLogger(__name__)

#: Environment variable that opts a process into telemetry.
OTEL_ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"

#: Maximum time spent flushing/shutting down on exit, in milliseconds. Kept
#: short so a collector that is slow or gone cannot hold a finished task open.
FLUSH_TIMEOUT_MILLIS = 1000
SHUTDOWN_TIMEOUT_MILLIS = 1000
_EXPORT_INTERVAL_MILLIS = 5000
_EXPORT_TIMEOUT_MILLIS = 2000
_LOG_SCHEDULE_DELAY_MILLIS = 2000

#: Service identity carried on every exported resource.
SERVICE_NAME = "snodo"

#: Closed attribute allow-list. Each key maps to the documented set of values
#: that may appear in a metric attribute; any other value becomes ``"other"``.
#: Keys absent from this mapping (task_id, job_id, path, error, ...) are
#: rejected outright.
ALLOWED_ATTRIBUTE_VALUES: dict[str, frozenset[str]] = {
    "outcome": frozenset(
        {
            "completed",
            "blocked",
            "escalated",
            "failed",
            "cancelled",
            "errored",
            "merged",
            "unmerged",
            "passed",
            "warned",
            "error",
            "success",
            "succeeded",
            "failure",
            "timed_out",
            "timeout",
            "halted",
            "pending",
            "running",
            "in_progress",
            "unknown",
            "other",
        }
    ),
    "halt_type": frozenset(
        {
            "blocker",
            "escalate",
            "escalated",
            "blocked",
            "validator_error",
            "internal_error",
            "environment_error",
            "constraint",
            "wf3",
            "max_iterations",
            "turn_budget_exhausted",
            "execution_error",
            "recovery_exhausted",
            "recovery_stalled",
            "head_not_moved",
            "no_file_operations",
            "none",
            "completed",
            "other",
        }
    ),
    "validator_name": frozenset(
        {
            "quality",
            "security",
            "architecture",
            "conventions",
            "acceptance",
            "protocol",
            "protocol_adherence",
            "planning",
            "llm",
            "config",
            "coverage_accountability",
            "diff_review",
            "protected_paths",
            "mass_deletion",
            "adr",
            "adr_judge",
            "judge",
            "tests",
            "docs",
            "review",
            "meta_spec",
            "change",
            "attempt_retry",
            "decision_shortlist",
            "retry_evidence",
            "other",
        }
    ),
    "verdict": frozenset(
        {"pass", "warn", "blocker", "error", "skipped", "reused", "other"}
    ),
    "model": frozenset(
        {
            "claude",
            "gpt",
            "deepseek",
            "gemini",
            "qwen",
            "llama",
            "mistral",
            "gemma",
            "glm",
            "kimi",
            "grok",
            "phi",
            "command",
            "other",
        }
    ),
    "provider": frozenset(
        {
            "anthropic",
            "openai",
            "openrouter",
            "google",
            "gemini",
            "cloudflare",
            "deepseek",
            "snodo-cloud",
            "chatgpt",
            "chatgpt-oauth",
            "ollama",
            "opencode",
            "litellm",
            "openai-compatible",
            "azure",
            "bedrock",
            "vertex",
            "groq",
            "mistral",
            "xai",
            "together",
            "fireworks",
            "other",
        }
    ),
    "token_kind": frozenset(
        {
            "input",
            "output",
            "prompt",
            "completion",
            "cache_read",
            "cache_write",
            "reasoning",
            "total",
            "other",
        }
    ),
    "phase": frozenset(
        {
            "pre",
            "post",
            "pre_execute",
            "post_execute",
            "mode_transition",
            "execute",
            "validate",
            "merge",
            "plan",
            "close",
            "other",
        }
    ),
    "role": frozenset(
        {
            "plan_runner",
            "job_wrapper",
            "task",
            "coder",
            "validator",
            "recon",
            "planner",
            "orchestrator",
            "cli",
            "dashboard",
            "agent",
            "mcp",
            "server",
            "other",
        }
    ),
}

#: Alternate spellings accepted on input and normalised to a canonical key.
_ATTRIBUTE_ALIASES = {
    "halt": "halt_type",
    "validator": "validator_name",
    "validator_id": "validator_name",
    "token": "token_kind",
    "token_type": "token_kind",
}

_MODEL_FAMILY_PREFIXES: dict[str, tuple[str, ...]] = {
    "claude": ("claude",),
    "gpt": ("gpt", "o1", "o3", "o4", "chatgpt"),
    "deepseek": ("deepseek",),
    "gemini": ("gemini",),
    "qwen": ("qwen",),
    "llama": ("llama",),
    "mistral": ("mistral", "mixtral", "codestral"),
    "gemma": ("gemma",),
    "glm": ("glm",),
    "kimi": ("kimi", "moonshot"),
    "grok": ("grok",),
    "phi": ("phi",),
    "command": ("command", "cohere"),
}

_DEFAULT_DURATION_NAME = "snodo.duration"
_DEFAULT_TOKENS_NAME = "snodo.tokens"
_DEFAULT_COST_NAME = "snodo.cost"

_lock = threading.RLock()
_enabled = False
_initialized = False
_role = ""
_meter_provider: Any = None
_logger_provider: Any = None
_meter: Any = None
_otel_logger: Any = None
_severity_info: Any = None
_instruments: dict[tuple[str, str, str], Any] = {}
_atexit_registered = False


def _debug_failure(operation: str, exc: BaseException) -> None:
    """Log a swallowed telemetry failure at debug level, never raising."""
    try:
        # Only the operation and exception class: an exporter exception can
        # carry the endpoint or headers, which must not be logged.
        _debug_logger.debug(
            "snodo telemetry %s failed (%s)", operation, type(exc).__name__
        )
    except Exception:
        return


def _snodo_version() -> str:
    try:
        from snodo.version import __version__

        return str(__version__)
    except Exception as exc:
        _debug_failure("version lookup", exc)
        return "unknown"


def _endpoint_configured() -> bool:
    try:
        return bool(os.environ.get(OTEL_ENDPOINT_ENV, "").strip())
    except Exception:
        return False


def _import_otel() -> dict[str, Any]:
    """Import the optional OpenTelemetry packages lazily.

    Raises ImportError (or any ImportError subclass) when the optional
    ``telemetry`` extra is not installed; the caller turns that into a no-op.
    """
    from opentelemetry.exporter.otlp.proto.http.log_exporter import (
        OTLPLogExporter,
    )
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
        OTLPMetricExporter,
    )
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource

    try:
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
    except ImportError:  # pragma: no cover - OpenTelemetry SDK < 1.46 layout
        from opentelemetry.sdk._logs import LoggerProvider
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

    try:
        from opentelemetry.logs import SeverityNumber
    except ImportError:  # pragma: no cover - OpenTelemetry API < 1.46 layout
        from opentelemetry._logs import SeverityNumber

    return {
        "OTLPLogExporter": OTLPLogExporter,
        "OTLPMetricExporter": OTLPMetricExporter,
        "MeterProvider": MeterProvider,
        "PeriodicExportingMetricReader": PeriodicExportingMetricReader,
        "Resource": Resource,
        "LoggerProvider": LoggerProvider,
        "BatchLogRecordProcessor": BatchLogRecordProcessor,
        "SeverityNumber": SeverityNumber,
    }


def _build_resource(imports: dict[str, Any], role: str) -> Any:
    """Build the resource without the SDK's random instance id or process id."""
    return imports["Resource"](
        {
            "service.name": SERVICE_NAME,
            "service.version": _snodo_version(),
            "snodo.role": role,
        }
    )


def _make_meter_provider(
    imports: dict[str, Any],
    resource: Any,
    metric_reader: Any = None,
    meter_provider: Any = None,
) -> Any:
    if meter_provider is not None:
        return meter_provider
    if metric_reader is None:
        exporter = imports["OTLPMetricExporter"]()
        metric_reader = imports["PeriodicExportingMetricReader"](
            exporter,
            export_interval_millis=_EXPORT_INTERVAL_MILLIS,
            export_timeout_millis=_EXPORT_TIMEOUT_MILLIS,
        )
    provider_cls = imports["MeterProvider"]
    try:
        return provider_cls(
            metric_readers=[metric_reader],
            resource=resource,
            shutdown_on_exit=False,
        )
    except TypeError:  # pragma: no cover - older SDK without shutdown_on_exit
        return provider_cls(metric_readers=[metric_reader], resource=resource)


def _make_logger_provider(
    imports: dict[str, Any],
    resource: Any,
    log_exporter: Any = None,
    logger_provider: Any = None,
) -> Any:
    if logger_provider is not None:
        return logger_provider
    if log_exporter is None:
        log_exporter = imports["OTLPLogExporter"]()
    if hasattr(log_exporter, "on_emit") and not hasattr(log_exporter, "export"):
        processor = log_exporter
    else:
        try:
            processor = imports["BatchLogRecordProcessor"](
                log_exporter,
                schedule_delay_millis=_LOG_SCHEDULE_DELAY_MILLIS,
                export_timeout_millis=_EXPORT_TIMEOUT_MILLIS,
            )
        except TypeError:  # pragma: no cover - older SDK keyword support
            processor = imports["BatchLogRecordProcessor"](log_exporter)
    provider_cls = imports["LoggerProvider"]
    try:
        provider = provider_cls(resource=resource, shutdown_on_exit=False)
    except TypeError:  # pragma: no cover - older SDK without shutdown_on_exit
        provider = provider_cls(resource=resource)
    provider.add_log_record_processor(processor)
    return provider


def _reset_state_best_effort() -> None:
    global _enabled, _initialized, _role, _meter_provider, _logger_provider
    global _meter, _otel_logger, _severity_info, _atexit_registered
    _enabled = False
    _initialized = False
    _role = ""
    _meter_provider = None
    _logger_provider = None
    _meter = None
    _otel_logger = None
    _severity_info = None
    _instruments.clear()
    _atexit_registered = False


def init_telemetry(
    role: str,
    *,
    metric_reader: Any = None,
    log_exporter: Any = None,
    meter_provider: Any = None,
    logger_provider: Any = None,
) -> bool:
    """Enable telemetry for this process when the operator opted in.

    Returns ``True`` when telemetry is active and ``False`` when it is disabled
    (endpoint unset, optional packages missing, or any failure). Calling this
    more than once replaces any previous setup. Test callers may inject an
    in-memory reader/exporter or provider; production callers pass only a role.

    Role examples: ``"plan_runner"``, ``"job_wrapper"``, ``"task"``. The role
    is carried on the resource as ``snodo.role``.
    """
    global _enabled, _initialized, _role, _meter_provider, _logger_provider
    global _meter, _otel_logger, _severity_info, _atexit_registered
    try:
        if not _endpoint_configured():
            return False

        role_value = role.strip() if isinstance(role, str) else str(role)
        if not role_value:
            role_value = "unknown"

        imports = _import_otel()
        if not os.environ.get("SNODO_TELEMETRY_DEBUG"):
            for name in (
                "opentelemetry.exporter.otlp.proto.http.log_exporter",
                "opentelemetry.exporter.otlp.proto.http.metric_exporter",
                "opentelemetry.exporter.otlp.common.http",
                "opentelemetry.sdk.metrics._internal.export",
                "opentelemetry.sdk.logs._internal.export",
                "opentelemetry.sdk._logs._internal.export",
                "opentelemetry.sdk._shared_internal",
            ):
                logging.getLogger(name).setLevel(logging.CRITICAL + 1)
        resource = _build_resource(imports, role_value)

        with _lock:
            if _initialized or _enabled:
                _shutdown_locked(SHUTDOWN_TIMEOUT_MILLIS)

            mp = None
            lp = None
            try:
                mp = _make_meter_provider(
                    imports,
                    resource,
                    metric_reader=metric_reader,
                    meter_provider=meter_provider,
                )
                lp = _make_logger_provider(
                    imports,
                    resource,
                    log_exporter=log_exporter,
                    logger_provider=logger_provider,
                )
                version = _snodo_version()
                meter = mp.get_meter(SERVICE_NAME, version)
                otel_logger = lp.get_logger(SERVICE_NAME, version)
            except Exception:
                _safe_shutdown_provider(mp, "init metrics cleanup")
                _safe_shutdown_provider(lp, "init logs cleanup")
                raise

            _role = role_value
            _meter_provider = mp
            _logger_provider = lp
            _meter = meter
            _otel_logger = otel_logger
            _severity_info = imports["SeverityNumber"].INFO
            _instruments.clear()
            _initialized = True
            _enabled = True
            if not _atexit_registered:
                atexit.register(_atexit_shutdown)
                _atexit_registered = True
        return True
    except Exception as exc:
        _debug_failure("init_telemetry", exc)
        try:
            with _lock:
                if (
                    _initialized
                    or _enabled
                    or _meter_provider is not None
                    or _logger_provider is not None
                ):
                    _shutdown_locked(SHUTDOWN_TIMEOUT_MILLIS)
                _reset_state_best_effort()
        except Exception as reset_exc:
            _debug_failure("init_telemetry reset", reset_exc)
        return False


def is_enabled() -> bool:
    """Return whether telemetry is active in this process. Never imports OTel."""
    try:
        return bool(_enabled)
    except Exception:
        return False


def _normalise_model(value: str) -> str:
    model = value
    if model in ALLOWED_ATTRIBUTE_VALUES["model"]:
        return model
    # Model ids often carry a provider prefix (openai/gpt-4o, @cf/meta/llama).
    leaf = model.rsplit("/", 1)[-1]
    for family, prefixes in _MODEL_FAMILY_PREFIXES.items():
        if leaf == family or leaf.startswith(prefixes):
            return family
    return "other"


def _sanitize_value(key: str, value: Any) -> str:
    if not isinstance(value, str):
        return "other"
    normalised = value.strip().lower()
    if key == "role":
        normalised = normalised.replace("-", "_").replace(" ", "_")
    if not normalised:
        return "other"
    if key == "model":
        return _normalise_model(normalised)
    if normalised in ALLOWED_ATTRIBUTE_VALUES[key]:
        return normalised
    return "other"


def sanitize_metric_attributes(attributes: Any) -> dict[str, str]:
    """Return only allow-listed metric attributes with bounded string values.

    Disallowed keys (including every identifier and path) are dropped. Allowed
    keys whose values are outside the documented set become ``"other"``.
    Missing (``None``) values are omitted.
    """
    try:
        if not isinstance(attributes, Mapping):
            return {}
        sanitized: dict[str, str] = {}
        for raw_key, raw_value in attributes.items():
            if not isinstance(raw_key, str):
                continue
            key = _ATTRIBUTE_ALIASES.get(raw_key, raw_key)
            if key not in ALLOWED_ATTRIBUTE_VALUES:
                continue
            if raw_value is None:
                continue
            sanitized[key] = _sanitize_value(key, raw_value)
        return sanitized
    except Exception as exc:
        _debug_failure("sanitize_metric_attributes", exc)
        return {}


# Backwards/forwards friendly private name used by tests in this repo.
_sanitize_attributes = sanitize_metric_attributes


def _coerce_number(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _get_instrument(kind: str, name: str, unit: str = "") -> Any:
    key = (kind, name, unit)
    instrument = _instruments.get(key)
    if instrument is not None:
        return instrument
    with _lock:
        instrument = _instruments.get(key)
        if instrument is None:
            if _meter is None:
                return None
            if kind == "counter":
                instrument = _meter.create_counter(name, unit=unit)
            else:
                instrument = _meter.create_histogram(name, unit=unit)
            _instruments[key] = instrument
        return instrument


def record_counter(
    name: str,
    value: int | float = 1,
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Increment the named counter by *value* with bounded attributes."""
    try:
        if not _enabled:
            return
        if not isinstance(name, str) or not name:
            return
        number = _coerce_number(value)
        if number is None:
            return
        instrument = _get_instrument("counter", name)
        if instrument is None:
            return
        instrument.add(number, sanitize_metric_attributes(attributes))
    except Exception as exc:
        _debug_failure("record_counter", exc)


def record_measurement(
    name: str,
    value: float | int | None,
    unit: Any = "",
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Record one measurement (histogram point) on *name*.

    ``None`` is a missing measurement and emits nothing. The third positional
    argument may be either the unit string or, for convenience, the attribute
    mapping.
    """
    try:
        if not _enabled:
            return
        if not isinstance(name, str) or not name:
            return
        if isinstance(unit, Mapping) and attributes is None:
            attributes = unit
            unit = ""
        if not isinstance(unit, str):
            unit = ""
        number = _coerce_number(value)
        if number is None:
            return
        instrument = _get_instrument("histogram", name, unit)
        if instrument is None:
            return
        instrument.record(number, sanitize_metric_attributes(attributes))
    except Exception as exc:
        _debug_failure("record_measurement", exc)


def record_duration(
    name: str,
    milliseconds: float | int | None,
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Record a duration in milliseconds; ``None`` stays missing."""
    try:
        if not _enabled:
            return
        record_measurement(name, milliseconds, "ms", attributes)
    except Exception as exc:
        _debug_failure("record_duration", exc)


def record_tokens(
    name: str,
    count: int | float | None,
    token_kind: str = "total",
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Record a token count; ``None`` stays missing rather than zero."""
    try:
        if not _enabled:
            return
        merged: dict[str, Any] = {}
        if isinstance(attributes, Mapping):
            merged.update(attributes)
        if token_kind is not None:
            merged.setdefault("token_kind", token_kind)
        record_measurement(name, count, "{token}", merged)
    except Exception as exc:
        _debug_failure("record_tokens", exc)


def record_cost(
    name: str,
    amount_usd: float | int | None,
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Record a cost in USD; ``None`` stays missing rather than zero."""
    try:
        if not _enabled:
            return
        record_measurement(name, amount_usd, "USD", attributes)
    except Exception as exc:
        _debug_failure("record_cost", exc)


def _to_log_value(value: Any) -> Any:
    """Convert a field value to an OpenTelemetry-safe attribute value."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (list, tuple)):
        converted = [_to_log_value(item) for item in value]
        converted = [item for item in converted if item is not None]
        if converted and all(
            isinstance(item, type(converted[0]))
            and isinstance(item, (str, int, float, bool))
            for item in converted
        ):
            return converted
        return json.dumps(list(value), sort_keys=True, default=str)
    if isinstance(value, Mapping):
        return json.dumps(dict(value), sort_keys=True, default=str)
    return str(value)


def _sanitize_log_fields(fields: Any) -> dict[str, Any]:
    if not isinstance(fields, Mapping):
        return {}
    out: dict[str, Any] = {}
    for raw_key, raw_value in fields.items():
        key = raw_key if isinstance(raw_key, str) else str(raw_key)
        converted = _to_log_value(raw_value)
        if converted is not None:
            out[key] = converted
    return out


def record_log(
    name: str,
    fields: Mapping[str, Any] | None = None,
    *,
    attributes: Mapping[str, Any] | None = None,
) -> None:
    """Emit one structured log record named *name* with dictionary *fields*.

    Log fields are uncapped structured data: identifiers, paths and
    justifications belong here, not in metrics. The module itself never adds
    secrets, prompts or credentials to a record.
    """
    try:
        if not _enabled:
            return
        if not isinstance(name, str) or not name:
            return
        raw_fields = fields if fields is not None else attributes
        sanitized_fields = _sanitize_log_fields(raw_fields)
        if _otel_logger is None:
            return
        _otel_logger.emit(
            body=name,
            attributes=sanitized_fields,
            event_name=name,
            severity_number=_severity_info,
        )
    except Exception as exc:
        _debug_failure("record_log", exc)


def flush_telemetry(timeout_millis: int = FLUSH_TIMEOUT_MILLIS) -> None:
    """Force-flush pending metrics and logs within a short bounded wait."""
    try:
        if not _enabled:
            return
        with _lock:
            mp = _meter_provider
            lp = _logger_provider
        timeout = _bounded_timeout(timeout_millis)
        if lp is not None:
            try:
                lp.force_flush(timeout_millis=timeout)
            except Exception as exc:
                _debug_failure("flush logs", exc)
        if mp is not None:
            try:
                mp.force_flush(timeout_millis=timeout)
            except Exception as exc:
                _debug_failure("flush metrics", exc)
    except Exception as exc:
        _debug_failure("flush_telemetry", exc)


def _bounded_timeout(timeout_millis: Any) -> int:
    try:
        value = int(timeout_millis)
    except Exception:
        return FLUSH_TIMEOUT_MILLIS
    if value <= 0:
        return FLUSH_TIMEOUT_MILLIS
    return min(value, SHUTDOWN_TIMEOUT_MILLIS)


def _safe_shutdown_provider(
    provider: Any, operation: str, timeout_millis: int = SHUTDOWN_TIMEOUT_MILLIS
) -> None:
    if provider is None:
        return
    timeout = _bounded_timeout(timeout_millis)
    try:
        provider.force_flush(timeout_millis=timeout)
    except Exception as exc:
        _debug_failure(f"force_flush {operation}", exc)
    try:
        provider.shutdown(timeout_millis=timeout)
    except Exception as exc:
        _debug_failure(f"shutdown {operation}", exc)


def _shutdown_locked(timeout_millis: int) -> None:
    """Shut down providers while holding ``_lock`` and clear module state."""
    global _enabled, _initialized, _role, _meter_provider, _logger_provider
    global _meter, _otel_logger, _severity_info, _atexit_registered
    _enabled = False
    lp = _logger_provider
    mp = _meter_provider
    _initialized = False
    _role = ""
    _meter_provider = None
    _logger_provider = None
    _meter = None
    _otel_logger = None
    _severity_info = None
    _instruments.clear()
    if _atexit_registered:
        try:
            atexit.unregister(_atexit_shutdown)
        except Exception as exc:
            _debug_failure("unregister atexit", exc)
        _atexit_registered = False
    _safe_shutdown_provider(lp, "logs", timeout_millis)
    _safe_shutdown_provider(mp, "metrics", timeout_millis)


def shutdown_telemetry(timeout_millis: int = SHUTDOWN_TIMEOUT_MILLIS) -> None:
    """Flush and shut down telemetry. Safe to call more than once or disabled."""
    try:
        with _lock:
            if not _initialized and not _enabled and _meter_provider is None and _logger_provider is None:
                return
            _shutdown_locked(_bounded_timeout(timeout_millis))
    except Exception as exc:
        _debug_failure("shutdown_telemetry", exc)
        try:
            with _lock:
                _reset_state_best_effort()
        except Exception as reset_exc:
            _debug_failure("shutdown_telemetry reset", reset_exc)


def _atexit_shutdown() -> None:
    """atexit hook: flush and shut down with a short bounded wait."""
    try:
        shutdown_telemetry(SHUTDOWN_TIMEOUT_MILLIS)
    except Exception as exc:
        _debug_failure("atexit shutdown", exc)


# Small, discoverable aliases for callers preferring shorter names.
init = init_telemetry
initialize_telemetry = init_telemetry
increment_counter = record_counter
counter = record_counter
measurement = record_measurement
record_histogram = record_measurement
record_duration_ms = record_duration
record_token_usage = record_tokens
record_cost_usd = record_cost
log_event = record_log
record_log_record = record_log
flush = flush_telemetry
shutdown = shutdown_telemetry
reset_telemetry = shutdown_telemetry
reset = shutdown_telemetry
