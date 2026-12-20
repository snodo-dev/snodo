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

import math
from collections.abc import Mapping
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


def on_audit_event(event: Any, audit_log: Any = None) -> None:
    """Turn one audit event into facade calls. Never raises.

    ``audit_log`` is accepted because the audit listener hook passes it; this
    listener is read-only over the event and never writes to the log.
    """
    try:
        if not telemetry.is_enabled():
            return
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


def register_audit_listener() -> None:
    """Register the audit listener when telemetry is enabled.

    When telemetry is disabled this does nothing and imports nothing beyond
    the facade. The audit registry is idempotent for the same callable, so
    repeated calls register exactly one listener.
    """
    try:
        if not telemetry.is_enabled():
            return
        from snodo.infrastructure.audit import register_event_listener

        register_event_listener(on_audit_event)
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
