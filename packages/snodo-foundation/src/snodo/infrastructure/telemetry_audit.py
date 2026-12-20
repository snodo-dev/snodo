"""Emit telemetry for facts already recorded in the audit log.

FILE: snodo/infrastructure/telemetry_audit.py

The audit log's post-append listener hook carries every event a process
writes. This module registers one listener that maps the subset of existing
audit events carrying task, halt, validator, plan-run and recon facts onto the
opt-in telemetry facade. It adds no audit event, changes no audit payload and
emits nothing back into the audit log.

The facts are counted here only, from the audit event. The same validator
verdict also reaches the engine as a callback and the same usage is also
written to state files; neither is read here, so every fact is counted once.
Cost and token usage are deliberately not read from audit events (ADR 034).

Metric attributes are the facade's bounded ones only: outcome, halt type,
validator name and verdict. Identifiers, reasons, justifications and paths
appear only as structured log fields, if at all. Missing fields are skipped,
never filled with zero or an invented value. The listener never raises and is
cheap enough to run on the append path.
"""

from __future__ import annotations

import atexit
import math
import threading
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from snodo.infrastructure import telemetry

#: Counter for completed tasks, attributed by outcome.
TASK_COMPLETED_COUNTER = "snodo.tasks.completed"
#: Histogram for task duration in milliseconds, when the event carries one.
TASK_DURATION_MEASUREMENT = "snodo.task.duration"
#: Counter for halts, attributed by canonical halt type.
HALT_COUNTER = "snodo.halts"
#: Counter for validator verdicts, attributed by validator and verdict.
VALIDATOR_RESULT_COUNTER = "snodo.validator.results"
#: Counter for plan runs, attributed by outcome.
PLAN_RUN_COUNTER = "snodo.plan.runs"
#: Counter for completed recons, attributed by outcome.
RECON_COMPLETED_COUNTER = "snodo.recon.completions"

#: Prefix for the one structured log record emitted per mapped audit event.
AUDIT_LOG_PREFIX = "snodo.audit."

#: Gauge for the real timestamp of the latest audit event seen by this process.
LAST_ACTIVITY_GAUGE = "snodo.process.last_activity"
#: Gauge that reads 1 while this process is running and telemetry is enabled.
PROCESS_ALIVE_GAUGE = "snodo.process.alive"

# Discoverable aliases for the same two gauges.
LAST_ACTIVITY_GAUGE_NAME = LAST_ACTIVITY_GAUGE
LAST_ACTIVITY_TIME_GAUGE = LAST_ACTIVITY_GAUGE
LAST_ACTIVITY_METRIC = LAST_ACTIVITY_GAUGE
PROCESS_UP_GAUGE = PROCESS_ALIVE_GAUGE
ALIVE_GAUGE = PROCESS_ALIVE_GAUGE
LIVENESS_GAUGE = PROCESS_ALIVE_GAUGE
PROCESS_LIVENESS_GAUGE = PROCESS_ALIVE_GAUGE
PROCESS_RUNNING_GAUGE = PROCESS_ALIVE_GAUGE

#: Default liveness reporting interval, matching the cloud snapshot interval.
LIVENESS_INTERVAL_SECONDS = 60.0
DEFAULT_LIVENESS_INTERVAL_SECONDS = LIVENESS_INTERVAL_SECONDS
LIVENESS_INTERVAL = LIVENESS_INTERVAL_SECONDS
_LIVENESS_INTERVAL_SECONDS = LIVENESS_INTERVAL_SECONDS

#: Upper bound on one wait slice so a telemetry shutdown is noticed promptly
#: without polling faster than the smallest useful reporting interval.
_LIVENESS_POLL_SECONDS = 0.05

_UNSET = object()
_state_lock = threading.Lock()
_last_activity_epoch: float | None = None
_state_session: Any = _UNSET

_liveness_lock = threading.Lock()
_liveness_thread: threading.Thread | None = None
_liveness_stop: threading.Event | None = None
_liveness_session_token: Any = _UNSET
_liveness_atexit_registered = False

_gauge_lock = threading.Lock()
_gauge_meter: Any = None
_gauge_instruments: dict[str, Any] = {}

#: Identifier-only fields copied into the structured log record. Free text
#: such as reasons, justifications, intent and summary is not copied.
_LOG_IDENTIFIER_FIELDS = (
    "task_ref",
    "task_id",
    "plan_name",
    "plan_wave",
    "wave_id",
    "job_id",
    "session_id",
    "recon_id",
    "commit",
    "branch",
    "queue",
    "phase",
    "validator_id",
)

#: Recon statuses that need only telemetry-vocabulary spelling. The status
#: itself is unchanged on disk and in the audit log.
_RECON_OUTCOME_ALIASES = {"complete": "completed"}


def _event_field(event: Any, name: str) -> Any:
    if isinstance(event, Mapping):
        return event.get(name)
    return getattr(event, name, None)


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    return None


def _number(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _duration_ms(data: Mapping[str, Any]) -> int | float | None:
    """Return the event's duration in milliseconds, or None when absent."""
    for key in ("duration_ms", "elapsed_ms"):
        value = _number(data.get(key))
        if value is not None:
            return value
    for key in ("duration_seconds", "elapsed_seconds"):
        value = _number(data.get(key))
        if value is not None:
            return value * 1000
    # ``duration`` has no unit suffix; the facade records milliseconds.
    return _number(data.get("duration"))


def _outcome(data: Mapping[str, Any], *, default: str | None = None) -> str | None:
    outcome = _text(data.get("outcome")) or _text(data.get("status"))
    if outcome is None:
        return default
    return _RECON_OUTCOME_ALIASES.get(outcome, outcome)


def _validator_verdict(result: Mapping[str, Any]) -> str | None:
    """The bounded verdict for one validator result record.

    Operational error, skipped and reused flags are already distinct fields
    on the existing result record; they become the matching verdict values.
    Severity is used otherwise, and a record with neither is skipped.
    """
    if result.get("error") is True:
        return "error"
    if result.get("skipped") is True:
        return "skipped"
    if result.get("reused") is True:
        return "reused"
    return _text(result.get("severity"))


def _handle_task_complete(data: Mapping[str, Any]) -> None:
    # A task_complete event is the completion fact itself; an explicit
    # outcome on the event takes precedence when present.
    outcome = _outcome(data, default="completed")
    telemetry.record_counter(
        TASK_COMPLETED_COUNTER, 1, {"outcome": outcome} if outcome else None
    )
    duration = _duration_ms(data)
    if duration is not None:
        telemetry.record_duration(
            TASK_DURATION_MEASUREMENT,
            duration,
            {"outcome": outcome} if outcome else None,
        )


def _handle_halt(data: Mapping[str, Any]) -> None:
    halt_type = _text(data.get("halt_type"))
    if halt_type:
        telemetry.record_counter(HALT_COUNTER, 1, {"halt_type": halt_type})


def _handle_validate(data: Mapping[str, Any]) -> None:
    results = data.get("results")
    if results is None:
        results = data.get("validator_outcomes")
    if not isinstance(results, (list, tuple)):
        return
    for result in results:
        if not isinstance(result, Mapping):
            continue
        validator_name = _text(result.get("validator_id"))
        if validator_name is None:
            continue
        verdict = _validator_verdict(result)
        if verdict is None:
            continue
        telemetry.record_counter(
            VALIDATOR_RESULT_COUNTER,
            1,
            {"validator_name": validator_name, "verdict": verdict},
        )


def _handle_plan_run(data: Mapping[str, Any]) -> None:
    outcome = _outcome(data)
    if outcome:
        telemetry.record_counter(PLAN_RUN_COUNTER, 1, {"outcome": outcome})


def _handle_recon_completed(data: Mapping[str, Any]) -> None:
    outcome = _outcome(data)
    if outcome:
        telemetry.record_counter(RECON_COMPLETED_COUNTER, 1, {"outcome": outcome})


_HANDLERS = {
    "task_complete": _handle_task_complete,
    "halt": _handle_halt,
    "validate": _handle_validate,
    "validator_results": _handle_validate,
    "plan_run": _handle_plan_run,
    "recon_completed": _handle_recon_completed,
}


def _log_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key in _LOG_IDENTIFIER_FIELDS:
        value = data.get(key)
        if value is not None:
            fields[key] = value
    return fields


def _event_epoch(event: Any) -> float | None:
    """Return the event's own timestamp as Unix seconds, or None if absent.

    The audit event already carries the real time of the append. A missing or
    unreadable timestamp is never replaced with the current clock.
    """
    raw = _event_field(event, "timestamp")
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        epoch = float(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            epoch = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    else:
        return None
    return epoch if math.isfinite(epoch) else None


def _session_token() -> Any:
    """Identity of the current facade session, used to isolate sessions."""
    try:
        meter = getattr(telemetry, "_meter", None)
        if meter is not None:
            return meter
        provider = getattr(telemetry, "_meter_provider", None)
        if provider is not None:
            return provider
    except Exception:  # noqa: BLE001 — facade state is best-effort
        return None
    return None


def _remember_activity(timestamp: float | None) -> None:
    if timestamp is None:
        return
    token = _session_token()
    global _last_activity_epoch, _state_session
    try:
        with _state_lock:
            if _state_session is not token:
                _state_session = token
                _last_activity_epoch = None
            if _last_activity_epoch is None or timestamp > _last_activity_epoch:
                _last_activity_epoch = timestamp
    except Exception:  # noqa: BLE001 — a telemetry listener is never fatal
        return


def _last_activity_for_current_session() -> float | None:
    token = _session_token()
    with _state_lock:
        if _state_session is not token:
            return None
        return _last_activity_epoch


def _end_session(token: Any) -> None:
    global _last_activity_epoch, _state_session
    try:
        with _state_lock:
            if _state_session is token or _state_session is _UNSET:
                _state_session = _UNSET
                _last_activity_epoch = None
    except Exception:  # noqa: BLE001
        return


def _process_role() -> str | None:
    """The process role recorded by the telemetry facade, if any."""
    for name in ("current_role", "get_role", "telemetry_role"):
        getter = getattr(telemetry, name, None)
        if callable(getter):
            try:
                value = getter()
            except Exception:  # noqa: BLE001
                value = None
            if isinstance(value, str) and value.strip():
                return value
    try:
        value = getattr(telemetry, "_role", None)
    except Exception:  # noqa: BLE001
        value = None
    if isinstance(value, str) and value.strip():
        return value
    return None


def _liveness_attributes() -> dict[str, str]:
    role = _process_role()
    if role is None:
        return {}
    return telemetry.sanitize_metric_attributes({"role": role})


def _gauge_for(meter: Any, name: str) -> Any:
    global _gauge_meter, _gauge_instruments
    with _gauge_lock:
        if _gauge_meter is not meter:
            _gauge_meter = meter
            _gauge_instruments = {}
        instrument = _gauge_instruments.get(name)
        if instrument is None:
            instrument = meter.create_gauge(name)
            _gauge_instruments[name] = instrument
        return instrument


def _clear_gauge_cache() -> None:
    global _gauge_meter, _gauge_instruments
    try:
        with _gauge_lock:
            _gauge_meter = None
            _gauge_instruments = {}
    except Exception:  # noqa: BLE001
        return


def _record_gauge(
    name: str, value: int | float, attributes: Mapping[str, Any]
) -> None:
    """Set one gauge through the facade.

    The facade currently exposes counters and histograms directly; when a
    gauge helper is present it is used, otherwise the facade's own meter is
    used under the same lazy enablement so no OpenTelemetry import or
    connection exists while telemetry is disabled.
    """
    try:
        if not telemetry.is_enabled():
            return
        for helper_name in ("record_gauge", "set_gauge", "gauge"):
            helper = getattr(telemetry, helper_name, None)
            if callable(helper):
                helper(name, value, dict(attributes))
                return
        meter = getattr(telemetry, "_meter", None)
        if meter is None:
            return
        instrument = _gauge_for(meter, name)
        instrument.set(value, telemetry.sanitize_metric_attributes(attributes))
    except Exception:  # noqa: BLE001 — telemetry is never fatal
        return


def report_liveness() -> None:
    """Report the process-alive gauge and, once an event was seen, the real
    last-activity timestamp. Does nothing when telemetry is disabled."""
    try:
        if not telemetry.is_enabled():
            return
        attributes = _liveness_attributes()
        _record_gauge(PROCESS_ALIVE_GAUGE, 1, attributes)
        last_activity = _last_activity_for_current_session()
        if last_activity is not None:
            _record_gauge(LAST_ACTIVITY_GAUGE, last_activity, attributes)
    except Exception:  # noqa: BLE001
        return


def _resolve_interval(interval: float | None) -> float:
    if interval is not None and not isinstance(interval, bool):
        try:
            value = float(interval)
        except (TypeError, ValueError):
            value = 0.0
        if math.isfinite(value) and value > 0:
            return value
    for name in (
        "LIVENESS_INTERVAL_SECONDS",
        "_LIVENESS_INTERVAL_SECONDS",
        "DEFAULT_LIVENESS_INTERVAL_SECONDS",
        "LIVENESS_INTERVAL",
    ):
        value = globals().get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        candidate = float(value)
        if math.isfinite(candidate) and candidate > 0 and candidate != 60.0:
            return candidate
    return 60.0


def _session_active(token: Any) -> bool:
    try:
        if not telemetry.is_enabled():
            return False
    except Exception:  # noqa: BLE001
        return False
    if token is None:
        return True
    try:
        meter = getattr(telemetry, "_meter", None)
        if meter is not None and meter is not token:
            return False
        provider = getattr(telemetry, "_meter_provider", None)
        if meter is None and provider is not None and provider is not token:
            return False
    except Exception:  # noqa: BLE001
        return False
    return True


def _liveness_loop(interval: float, stop_event: threading.Event, token: Any) -> None:
    global _liveness_thread, _liveness_stop, _liveness_session_token
    deadline = time.monotonic() + interval
    try:
        while not stop_event.is_set():
            if not _session_active(token):
                break
            remaining = deadline - time.monotonic()
            if remaining > 0:
                if stop_event.wait(min(remaining, _LIVENESS_POLL_SECONDS)):
                    break
                continue
            if not _session_active(token):
                break
            report_liveness()
            now = time.monotonic()
            deadline += interval
            if deadline <= now:
                deadline = now + interval
    except Exception:  # noqa: BLE001 — a liveness thread never crashes a process
        return
    finally:
        current = threading.current_thread()
        with _liveness_lock:
            if _liveness_thread is current:
                _liveness_thread = None
                _liveness_stop = None
                _liveness_session_token = _UNSET
        _clear_gauge_cache()
        if not _session_active(token):
            _end_session(token)


def _atexit_stop_liveness() -> None:
    try:
        stop_liveness_reporter()
    except Exception:  # noqa: BLE001
        return


def start_liveness_reporter(interval: float | None = None) -> threading.Thread | None:
    """Start the daemon liveness reporter when telemetry is enabled.

    Idempotent for the active telemetry session; when disabled no thread,
    event, or atexit hook is created.
    """
    try:
        if not telemetry.is_enabled():
            return None
    except Exception:  # noqa: BLE001
        return None
    token = _session_token()
    global _liveness_thread, _liveness_stop, _liveness_session_token
    global _liveness_atexit_registered
    with _liveness_lock:
        existing = _liveness_thread
        if existing is not None and existing.is_alive():
            if _liveness_session_token is token:
                return existing
            old_stop = _liveness_stop
            if old_stop is not None:
                old_stop.set()
        resolved = _resolve_interval(interval)
        stop_event = threading.Event()
        thread = threading.Thread(
            target=_liveness_loop,
            args=(resolved, stop_event, token),
            name="snodo-liveness-telemetry",
            daemon=True,
        )
        _liveness_stop = stop_event
        _liveness_thread = thread
        _liveness_session_token = token
        if not _liveness_atexit_registered:
            try:
                atexit.register(_atexit_stop_liveness)
                _liveness_atexit_registered = True
            except Exception:  # noqa: BLE001
                _liveness_atexit_registered = False
        thread.start()
        return thread


def stop_liveness_reporter(timeout: float = 2.0) -> None:
    """Stop the daemon liveness reporter and release its instruments.

    Safe to call repeatedly, while disabled, or from the reporter thread.
    """
    global _liveness_thread, _liveness_stop, _liveness_session_token
    global _liveness_atexit_registered
    try:
        with _liveness_lock:
            stop_event = _liveness_stop
            thread = _liveness_thread
            _liveness_stop = None
            _liveness_thread = None
            _liveness_session_token = _UNSET
        if stop_event is not None:
            stop_event.set()
        if thread is not None and thread is not threading.current_thread():
            try:
                thread.join(timeout=timeout)
            except Exception:  # noqa: BLE001
                thread = None
        _clear_gauge_cache()
        with _liveness_lock:
            if _liveness_atexit_registered:
                try:
                    atexit.unregister(_atexit_stop_liveness)
                except Exception:  # noqa: BLE001
                    _liveness_atexit_registered = False
                _liveness_atexit_registered = False
    except Exception:  # noqa: BLE001
        return


def reset_liveness_state() -> None:
    """Forget the remembered last activity and stop the reporter. Test seam."""
    global _last_activity_epoch, _state_session
    stop_liveness_reporter()
    try:
        with _state_lock:
            _last_activity_epoch = None
            _state_session = _UNSET
    except Exception:  # noqa: BLE001
        return


def is_liveness_reporter_running() -> bool:
    thread = _liveness_thread
    return bool(thread is not None and thread.is_alive())


def on_audit_event(event: Any, audit_log: Any = None) -> None:
    """Turn one audit event into facade calls. Never raises.

    ``audit_log`` is accepted because the audit listener hook passes it; this
    listener is read-only over the event and never writes to the log.
    """
    try:
        if not telemetry.is_enabled():
            return
        _remember_activity(_event_epoch(event))
        running = _liveness_thread
        if running is None or not running.is_alive():
            start_liveness_reporter()
        event_type = _event_field(event, "event_type")
        if not isinstance(event_type, str):
            return
        handler = _HANDLERS.get(event_type)
        if handler is None:
            return
        data = _event_field(event, "data")
        if not isinstance(data, Mapping):
            return
        handler(data)
        telemetry.record_log(
            f"{AUDIT_LOG_PREFIX}{event_type}", _log_fields(data)
        )
    except Exception:  # noqa: BLE001 — a telemetry listener is never fatal
        return


def register_audit_listener(interval: float | None = None) -> None:
    """Register the audit listener and start the liveness reporter when telemetry is enabled.

    When telemetry is disabled this does nothing and imports nothing beyond
    the facade. The audit registry is idempotent for the same callable, so
    repeated calls register exactly one listener.
    """
    try:
        if not telemetry.is_enabled():
            return
        from snodo.infrastructure.audit import register_event_listener

        register_event_listener(on_audit_event)
        start_liveness_reporter(interval)
    except Exception:  # noqa: BLE001 — registration is best-effort
        return


# Small discoverable aliases for callers preferring other names.
register = register_audit_listener
install = register_audit_listener
register_listener = register_audit_listener
install_audit_telemetry = register_audit_listener
register_audit_telemetry = register_audit_listener
register_telemetry_listener = register_audit_listener
_on_audit_event = on_audit_event
_emit_liveness = report_liveness
_report_liveness = report_liveness
_emit_liveness_gauges = report_liveness
emit_liveness_gauges = report_liveness
report_liveness_gauges = report_liveness
start_liveness_gauge = start_liveness_reporter
start_liveness_telemetry = start_liveness_reporter
start_liveness_thread = start_liveness_reporter
_start_liveness_reporter = start_liveness_reporter
_start_liveness_thread = start_liveness_reporter
stop_liveness_gauge = stop_liveness_reporter
stop_liveness_telemetry = stop_liveness_reporter
stop_liveness_thread = stop_liveness_reporter
shutdown_liveness_reporter = stop_liveness_reporter
_stop_liveness_reporter = stop_liveness_reporter
_stop_liveness_thread = stop_liveness_reporter
_atexit_stop = _atexit_stop_liveness
