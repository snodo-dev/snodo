"""Tests for CLI telemetry initialisation and queue run telemetry."""

from __future__ import annotations

import builtins
import importlib
import sys
import types
from types import SimpleNamespace

import pytest

from snodo.cli import main as main_module
from snodo.cli.commands.queue_run_cmd import (
    QUEUE_RUN_COUNTER,
    QUEUE_RUN_DURATION,
    QUEUE_RUN_LOG,
    _run_queue,
)
from snodo.infrastructure import telemetry
from snodo.infrastructure.queue_store import QueueStore


@pytest.fixture(autouse=True)
def _reset_telemetry(monkeypatch):
    telemetry.shutdown_telemetry()
    monkeypatch.delenv(telemetry.OTEL_ENDPOINT_ENV, raising=False)
    yield
    telemetry.shutdown_telemetry()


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


def _enable_in_memory(monkeypatch, roles: list[str]):
    _require_otel()
    try:
        from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    except Exception as exc:  # pragma: no cover - exercised only without extra
        pytest.skip(f"optional telemetry packages unavailable: {exc}")
    log_exporter_cls = _in_memory_log_exporter_class()
    if log_exporter_cls is None:
        pytest.skip("in-memory OpenTelemetry log exporter is unavailable")

    reader = InMemoryMetricReader()
    log_exporter = log_exporter_cls()
    real_init = telemetry.init_telemetry

    def init_with_exporters(role, **kwargs):
        roles.append(role)
        return real_init(role, metric_reader=reader, log_exporter=log_exporter)

    telemetry.shutdown_telemetry()
    monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
    monkeypatch.setattr(telemetry, "init_telemetry", init_with_exporters)
    return reader, log_exporter


def _metrics_by_name(reader) -> dict:
    data = reader.get_metrics_data()
    if data is None:
        return {}
    found = {}
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                found[metric.name] = (resource_metrics, metric)
    return found


def test_disabled_start_imports_no_otel_and_prints_nothing(monkeypatch, capsys):
    blocked: list[str] = []
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "opentelemetry" or name.startswith("opentelemetry."):
            blocked.append(name)
            raise AssertionError(f"unexpected import {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(
        main_module, "app", lambda args=None, standalone_mode=False: 0
    )
    had_audit_module = "snodo.infrastructure.telemetry_audit" in sys.modules

    assert main_module.main(["queue", "run"]) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert blocked == []
    assert telemetry.is_enabled() is False
    if not had_audit_module:
        assert "snodo.infrastructure.telemetry_audit" not in sys.modules


def test_enabled_start_with_in_memory_exporter_initialises_once(monkeypatch, capsys):
    roles: list[str] = []
    reader, _log_exporter = _enable_in_memory(monkeypatch, roles)
    called: list[bool] = []
    fake_audit = types.ModuleType("snodo.infrastructure.telemetry_audit")

    def register_audit_listener():
        called.append(True)

    fake_audit.register_audit_listener = register_audit_listener
    import snodo.infrastructure as infrastructure

    monkeypatch.setitem(
        sys.modules, "snodo.infrastructure.telemetry_audit", fake_audit
    )
    monkeypatch.setattr(
        infrastructure, "telemetry_audit", fake_audit, raising=False
    )
    monkeypatch.setattr(
        main_module, "app", lambda args=None, standalone_mode=False: 0
    )

    assert main_module.main(["queue", "run"]) == 0
    assert main_module.main(["queue", "run"]) == 0

    assert roles == ["orchestrator"]
    assert called == [True]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert telemetry.is_enabled() is True
    assert "snodo.queue.runs" not in _metrics_by_name(reader)


def test_queue_run_records_counter_duration_and_log(tmp_path, monkeypatch):
    roles: list[str] = []
    reader, log_exporter = _enable_in_memory(monkeypatch, roles)
    assert telemetry.init_telemetry("orchestrator") is True
    store = QueueStore(tmp_path)
    store.add("work")

    try:
        assert _run_queue(
            store, "default", tmp_path, lambda args: 0, SimpleNamespace,
            ".snodo/protocol.yml", False, False, 1, pinned_base="main",
        ) == 0
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        resource_metrics, counter = metrics[QUEUE_RUN_COUNTER]
        points = counter.data.data_points
        assert len(points) == 1
        assert points[0].value == 1
        assert dict(points[0].attributes) == {"outcome": "completed"}
        assert "queue" not in points[0].attributes
        assert dict(resource_metrics.resource.attributes)["snodo.role"] == "orchestrator"

        _, duration = metrics[QUEUE_RUN_DURATION]
        assert duration.unit == "ms"
        duration_point = duration.data.data_points[0]
        assert duration_point.count == 1
        assert duration_point.sum >= 0
        assert dict(duration_point.attributes) == {"outcome": "completed"}

        finished = log_exporter.get_finished_logs()
        assert len(finished) == 1
        log_record = finished[0].log_record
        assert log_record.event_name == QUEUE_RUN_LOG
        fields = dict(log_record.attributes)
        assert fields["queue"] == "default"
        assert fields["outcome"] == "completed"
        assert "duration_ms" in fields
        assert "path" not in fields
    finally:
        telemetry.shutdown_telemetry()


def test_queue_run_failure_records_failed_outcome(tmp_path, monkeypatch):
    roles: list[str] = []
    reader, log_exporter = _enable_in_memory(monkeypatch, roles)
    assert telemetry.init_telemetry("orchestrator") is True
    store = QueueStore(tmp_path)
    store.add("stuck")

    try:
        assert _run_queue(
            store, "default", tmp_path, lambda args: 1, SimpleNamespace,
            ".snodo/protocol.yml", False, False, 1, pinned_base="main",
        ) == 1
        telemetry.flush_telemetry()

        _, counter = _metrics_by_name(reader)[QUEUE_RUN_COUNTER]
        assert dict(counter.data.data_points[0].attributes) == {"outcome": "failed"}
        finished = log_exporter.get_finished_logs()
        assert [dict(item.log_record.attributes)["queue"] for item in finished] == [
            "default"
        ]
    finally:
        telemetry.shutdown_telemetry()


def test_telemetry_errors_never_change_exit_code_or_output(tmp_path, monkeypatch, capsys):
    def fail(*_args, **_kwargs):
        raise RuntimeError("telemetry unavailable")

    monkeypatch.setattr(telemetry, "is_enabled", fail)
    monkeypatch.setattr(telemetry, "init_telemetry", fail)
    monkeypatch.setattr(telemetry, "flush_telemetry", fail)
    monkeypatch.setattr(
        main_module, "app", lambda args=None, standalone_mode=False: 7
    )

    assert main_module.main(["queue", "run"]) == 7
    assert capsys.readouterr() == ("", "")

    store = QueueStore(tmp_path)
    store.add("work")
    assert _run_queue(
        store, "default", tmp_path, lambda args: 0, SimpleNamespace,
        ".snodo/protocol.yml", False, False, 1, pinned_base="main",
    ) == 0
    assert capsys.readouterr() == ("", "")
