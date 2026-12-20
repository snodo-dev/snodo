"""Tests for audit-event telemetry (Fixes #1924).

Feeds representative audit events through the listener and checks the facade's
exported counters, measurements and structured log records, that disabled
telemetry registers nothing, and that missing fields are skipped safely.
"""

from __future__ import annotations

import importlib
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from snodo.infrastructure import audit, telemetry, telemetry_audit


@pytest.fixture(autouse=True)
def _isolated_telemetry(monkeypatch):
    before = list(audit._event_listeners)
    telemetry_audit.reset_liveness_state()
    telemetry.shutdown_telemetry()
    monkeypatch.delenv(telemetry.OTEL_ENDPOINT_ENV, raising=False)
    yield
    telemetry.shutdown_telemetry()
    telemetry_audit.reset_liveness_state()
    audit._event_listeners[:] = before


def _require_otel() -> None:
    try:
        telemetry._import_otel()
    except Exception as exc:  # pragma: no cover - exercised only without extra
        pytest.skip(f"optional telemetry packages unavailable: {exc}")


def _in_memory_log_exporter_class():
    candidates = (
        ("opentelemetry.sdk.logs.export", ("InMemoryLogRecordExporter", "InMemoryLogExporter")),
        ("opentelemetry.sdk._logs.export", ("InMemoryLogRecordExporter", "InMemoryLogExporter")),
    )
    for module_name, class_names in candidates:
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        for class_name in class_names:
            cls = getattr(module, class_name, None)
            if cls is not None:
                return cls
    return None


def _enable_in_memory(monkeypatch, role: str = "task"):
    _require_otel()
    try:
        from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    except Exception as exc:
        pytest.skip(f"optional telemetry packages unavailable: {exc}")
    log_exporter_cls = _in_memory_log_exporter_class()
    if log_exporter_cls is None:
        pytest.skip("in-memory OpenTelemetry log exporter is unavailable")
    reader = InMemoryMetricReader()
    log_exporter = log_exporter_cls()
    monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
    assert telemetry.init_telemetry(
        role, metric_reader=reader, log_exporter=log_exporter
    ) is True
    return reader, log_exporter


def _metrics_by_name(reader) -> dict:
    data = reader.get_metrics_data()
    if data is None:
        return {}
    found = {}
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                found[metric.name] = metric
    return found


def _counter_points(metric) -> dict:
    return {
        tuple(sorted(dict(point.attributes).items())): point.value
        for point in metric.data.data_points
    }


def _point_for(metric, **attributes):
    wanted = tuple(sorted(attributes.items()))
    for point in metric.data.data_points:
        if tuple(sorted(dict(point.attributes).items())) == wanted:
            return point
    raise AssertionError(f"no data point with attributes {attributes}")


def _event(event_type: str, data):
    return SimpleNamespace(
        sequence=1,
        timestamp="2026-12-20T00:00:00+00:00",
        event_type=event_type,
        project_id="local:test",
        data=data,
    )


def test_disabled_registers_no_listener(monkeypatch):
    registered: list = []
    monkeypatch.setattr(
        audit, "register_event_listener", lambda listener: registered.append(listener)
    )
    before = list(audit._event_listeners)

    assert telemetry.is_enabled() is False
    assert telemetry_audit.register_audit_listener() is None
    assert telemetry_audit.register_audit_telemetry() is None

    assert registered == []
    assert audit._event_listeners == before


def test_enabled_registers_one_listener_and_task_complete_is_exported(
    monkeypatch, tmp_path
):
    reader, log_exporter = _enable_in_memory(monkeypatch)
    telemetry_audit.register_audit_listener()
    telemetry_audit.register_audit_listener()
    assert audit._event_listeners.count(telemetry_audit.on_audit_event) == 1

    log = audit.AuditLog(str(tmp_path / "audit.log"))
    payload = {
        "op": "task_complete",
        "task_ref": "task_1",
        "plan_name": "release",
        "plan_wave": 2,
        "job_id": "j_1",
        "session_id": "sess_1",
        "commit": "a" * 40,
        "duration_ms": 1250,
        # Identifier-ish and free-text fields that must only reach logs.
        "reason": "all good",
        "justification": "all validators passed",
    }
    event = log.append_event("task_complete", payload)
    telemetry.flush_telemetry()

    # The audit record itself is untouched and no telemetry event was added.
    assert event.data == payload
    assert log.verify_chain() is True
    assert [item.event_type for item in log.get_history()] == ["task_complete"]

    metrics = _metrics_by_name(reader)
    counter = metrics[telemetry_audit.TASK_COMPLETED_COUNTER]
    point = _point_for(counter, outcome="completed")
    assert point.value == 1
    for forbidden in ("task_ref", "plan_name", "plan_wave", "job_id", "session_id", "commit"):
        assert forbidden not in point.attributes

    duration = metrics[telemetry_audit.TASK_DURATION_MEASUREMENT]
    assert duration.unit == "ms"
    duration_point = _point_for(duration, outcome="completed")
    assert duration_point.count == 1
    assert duration_point.sum == 1250

    finished = log_exporter.get_finished_logs()
    assert len(finished) == 1
    record = finished[0].log_record
    assert record.event_name == "snodo.audit.task_complete"
    assert record.body == "snodo.audit.task_complete"
    fields = dict(record.attributes)
    assert fields == {
        "task_ref": "task_1",
        "plan_name": "release",
        "plan_wave": 2,
        "job_id": "j_1",
        "session_id": "sess_1",
        "commit": "a" * 40,
    }


def test_maps_halt_validator_plan_and_recon_events(monkeypatch):
    reader, log_exporter = _enable_in_memory(monkeypatch)

    telemetry_audit.on_audit_event(_event("halt", {
        "task_ref": "task_2",
        "halt_type": "blocker",
        "raw_halt_type": "recovery_stalled",
        "reason": "validator blocked the work",
        "plan_name": "release",
        "plan_wave": 2,
        "job_id": "j_2",
    }))
    telemetry_audit.on_audit_event(_event("validate", {
        "task_ref": "task_2",
        "phase": "post_execute",
        "job_id": "j_2",
        "outcome": "blocked",
        "results": [
            {"validator_id": "quality", "severity": "pass", "justification": "tests pass"},
            {"validator_id": "security", "severity": "blocker"},
            {"validator_id": "tests", "severity": "pass", "reused": True},
            {"validator_id": "docs", "severity": "blocker", "error": True},
            {"validator_id": "coverage_accountability", "severity": "pass", "skipped": True},
        ],
        "usage": [{"cost_usd": 99.0, "input_tokens": 1000}],
    }))
    telemetry_audit.on_audit_event(_event("plan_run", {
        "plan_name": "release",
        "outcome": "completed",
        "job_id": "j_3",
        "queue": "nightly",
        "trigger": "queue",
    }))
    telemetry_audit.on_audit_event(_event("recon_completed", {
        "recon_id": "rec_1",
        "status": "complete",
        "duration": 12.5,
        "summary": "answer summary",
    }))
    # Unknown event types are ignored.
    telemetry_audit.on_audit_event(_event("dispatch", {"task_ref": "task_ignored"}))
    telemetry.flush_telemetry()

    metrics = _metrics_by_name(reader)
    assert _counter_points(metrics[telemetry_audit.HALT_COUNTER]) == {
        (("halt_type", "blocker"),): 1,
    }

    validator_points = _counter_points(metrics[telemetry_audit.VALIDATOR_RESULT_COUNTER])
    assert validator_points == {
        (("validator_name", "quality"), ("verdict", "pass")): 1,
        (("validator_name", "security"), ("verdict", "blocker")): 1,
        (("validator_name", "tests"), ("verdict", "reused")): 1,
        (("validator_name", "docs"), ("verdict", "error")): 1,
        (("validator_name", "coverage_accountability"), ("verdict", "skipped")): 1,
    }

    assert _counter_points(metrics[telemetry_audit.PLAN_RUN_COUNTER]) == {
        (("outcome", "completed"),): 1,
    }
    assert _counter_points(metrics[telemetry_audit.RECON_COMPLETED_COUNTER]) == {
        (("outcome", "completed"),): 1,
    }
    # Usage and cost on audit events are never read (ADR 034).
    metric_names = set(metrics)
    assert not any("cost" in name or "token" in name for name in metric_names)

    finished = log_exporter.get_finished_logs()
    assert [entry.log_record.event_name for entry in finished] == [
        "snodo.audit.halt",
        "snodo.audit.validate",
        "snodo.audit.plan_run",
        "snodo.audit.recon_completed",
    ]
    halt_fields = dict(finished[0].log_record.attributes)
    assert halt_fields == {
        "task_ref": "task_2",
        "plan_name": "release",
        "plan_wave": 2,
        "job_id": "j_2",
    }
    validate_fields = dict(finished[1].log_record.attributes)
    assert validate_fields == {
        "task_ref": "task_2",
        "phase": "post_execute",
        "job_id": "j_2",
    }
    plan_fields = dict(finished[2].log_record.attributes)
    assert plan_fields == {
        "plan_name": "release",
        "job_id": "j_3",
        "queue": "nightly",
    }
    recon_fields = dict(finished[3].log_record.attributes)
    assert recon_fields == {"recon_id": "rec_1"}


def test_missing_fields_are_skipped_without_error(monkeypatch):
    reader, log_exporter = _enable_in_memory(monkeypatch)

    class ExplodingEvent:
        @property
        def event_type(self):
            raise RuntimeError("boom")

    # Each event is missing the field its metric requires; none raises and
    # none records a counter or an invented zero.
    telemetry_audit.on_audit_event(_event("halt", {"task_ref": "t_no_halt_type"}))
    telemetry_audit.on_audit_event(_event("validate", {
        "task_ref": "t_bad_results",
        "results": [
            {"validator_id": "quality"},
            {"severity": "pass"},
            "not-a-record",
        ],
    }))
    telemetry_audit.on_audit_event(_event("validate", {"task_ref": "t_no_results"}))
    telemetry_audit.on_audit_event(_event("plan_run", {"plan_name": "no_outcome"}))
    telemetry_audit.on_audit_event(_event("recon_completed", {"recon_id": "rec_no_status"}))
    telemetry_audit.on_audit_event(_event("task_complete", {"task_ref": "t_no_duration"}))
    telemetry_audit.on_audit_event(_event("task_complete", None))
    telemetry_audit.on_audit_event(_event("unknown_event", {"task_ref": "ignored"}))
    telemetry_audit.on_audit_event(ExplodingEvent())
    telemetry.flush_telemetry()

    metrics = _metrics_by_name(reader)
    for absent in (
        telemetry_audit.HALT_COUNTER,
        telemetry_audit.VALIDATOR_RESULT_COUNTER,
        telemetry_audit.PLAN_RUN_COUNTER,
        telemetry_audit.RECON_COMPLETED_COUNTER,
        telemetry_audit.TASK_DURATION_MEASUREMENT,
    ):
        assert absent not in metrics

    # A task_complete event is itself the completion fact, so it counts even
    # without an explicit outcome; its missing duration stays missing.
    assert _counter_points(metrics[telemetry_audit.TASK_COMPLETED_COUNTER]) == {
        (("outcome", "completed"),): 1,
    }
    # Every mapped event with a mapping payload produced one log row.
    assert len(log_exporter.get_finished_logs()) == 6


def _wait_until(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met before timeout")


def _gauge_metric(reader, name: str):
    metrics = _metrics_by_name(reader)
    assert name in metrics
    metric = metrics[name]
    assert type(metric.data).__name__ == "Gauge"
    return metric


def _event_at(event_type: str, data, timestamp: str):
    return SimpleNamespace(
        sequence=1,
        timestamp=timestamp,
        event_type=event_type,
        project_id="local:test",
        data=data,
    )


def test_liveness_gauges_repeat_at_interval_and_move_only_on_new_event(
    monkeypatch,
):
    reader, _ = _enable_in_memory(monkeypatch, role="task")
    telemetry_audit.register_audit_listener(interval=0.02)

    # No event has been seen yet: the process gauge is reported, while the
    # last-activity gauge stays absent rather than invented from the clock.
    def alive_reported():
        metrics = _metrics_by_name(reader)
        return telemetry_audit.PROCESS_ALIVE_GAUGE in metrics

    _wait_until(alive_reported)
    metrics = _metrics_by_name(reader)
    assert telemetry_audit.LAST_ACTIVITY_GAUGE not in metrics
    alive = _gauge_metric(reader, telemetry_audit.PROCESS_ALIVE_GAUGE)
    alive_point = _point_for(alive, role="task")
    assert alive_point.value == 1
    assert dict(alive_point.attributes) == {"role": "task"}

    first_timestamp = "2026-12-20T00:00:00+00:00"
    first_epoch = datetime.fromisoformat(first_timestamp).timestamp()
    telemetry_audit.on_audit_event(
        _event_at("dispatch", {"task_ref": "task_1"}, first_timestamp)
    )

    def last_activity_reported():
        return telemetry_audit.LAST_ACTIVITY_GAUGE in _metrics_by_name(reader)

    _wait_until(last_activity_reported)
    first = _gauge_metric(reader, telemetry_audit.LAST_ACTIVITY_GAUGE)
    first_point = _point_for(first, role="task")
    assert first_point.value == first_epoch
    assert dict(first_point.attributes) == {"role": "task"}
    first_seen_ns = first_point.time_unix_nano

    # The next interval re-sets the gauge with the same real timestamp.
    _wait_until(
        lambda: _point_for(
            _gauge_metric(reader, telemetry_audit.LAST_ACTIVITY_GAUGE), role="task"
        ).time_unix_nano
        > first_seen_ns
    )
    repeated = _point_for(
        _gauge_metric(reader, telemetry_audit.LAST_ACTIVITY_GAUGE), role="task"
    )
    assert repeated.value == first_epoch

    # A new event moves the gauge to that event's own timestamp.
    second_timestamp = "2026-12-20T00:01:00+00:00"
    second_epoch = datetime.fromisoformat(second_timestamp).timestamp()
    telemetry_audit.on_audit_event(
        _event_at("halt", {"halt_type": "blocker"}, second_timestamp)
    )
    _wait_until(
        lambda: _point_for(
            _gauge_metric(reader, telemetry_audit.LAST_ACTIVITY_GAUGE), role="task"
        ).value
        == second_epoch
    )
    moved = _point_for(
        _gauge_metric(reader, telemetry_audit.LAST_ACTIVITY_GAUGE), role="task"
    )
    assert moved.value == second_epoch
    assert dict(moved.attributes) == {"role": "task"}


def test_liveness_reporter_does_not_start_when_disabled(monkeypatch):
    before = {thread.ident for thread in threading.enumerate()}
    assert telemetry.is_enabled() is False
    assert telemetry_audit.start_liveness_reporter(interval=0.01) is None
    assert telemetry_audit.register_audit_listener() is None
    telemetry_audit.report_liveness()
    assert telemetry_audit.is_liveness_reporter_running() is False
    assert _liveness_named_threads() == []
    after = {thread.ident for thread in threading.enumerate()} - before
    assert not any(
        thread.ident in after and thread.name == "snodo-liveness-telemetry"
        for thread in threading.enumerate()
    )


def _liveness_named_threads():
    return [t for t in threading.enumerate() if t.name == "snodo-liveness-telemetry"]


def test_liveness_thread_stops_on_shutdown(monkeypatch):
    reader, _ = _enable_in_memory(monkeypatch, role="task")
    thread = telemetry_audit.start_liveness_reporter(interval=0.01)
    assert thread is not None and thread.daemon is True
    assert telemetry_audit.is_liveness_reporter_running() is True

    telemetry.flush_telemetry()
    telemetry.shutdown_telemetry()
    thread.join(timeout=1.0)
    assert not thread.is_alive()
    assert telemetry_audit.is_liveness_reporter_running() is False
    assert _liveness_named_threads() == []


def test_missing_event_timestamp_does_not_invent_last_activity(monkeypatch):
    reader, _ = _enable_in_memory(monkeypatch, role="task")
    telemetry_audit.register_audit_listener(interval=0.01)

    event = SimpleNamespace(
        sequence=1,
        event_type="halt",
        project_id="local:test",
        data={"halt_type": "blocker"},
    )
    telemetry_audit.on_audit_event(event)

    _wait_until(lambda: telemetry_audit.PROCESS_ALIVE_GAUGE in _metrics_by_name(reader))
    metrics = _metrics_by_name(reader)
    assert telemetry_audit.LAST_ACTIVITY_GAUGE not in metrics
