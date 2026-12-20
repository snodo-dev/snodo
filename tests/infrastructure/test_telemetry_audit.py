"""Tests for audit-event telemetry (Fixes #1924).

Feeds representative audit events through the listener and checks the facade's
exported counters, measurements and structured log records, that disabled
telemetry registers nothing, and that missing fields are skipped safely.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

from snodo.infrastructure import audit, telemetry, telemetry_audit


@pytest.fixture(autouse=True)
def _isolated_telemetry(monkeypatch):
    before = list(audit._event_listeners)
    telemetry.shutdown_telemetry()
    monkeypatch.delenv(telemetry.OTEL_ENDPOINT_ENV, raising=False)
    yield
    telemetry.shutdown_telemetry()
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
