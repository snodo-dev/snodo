"""Tests for the opt-in OpenTelemetry facade (Fixes #1921).

Covers:
- Disabled by default: every entry point is a no-op and nothing from
  OpenTelemetry is imported, threaded, or connected.
- Lazy failure when the optional ``telemetry`` extra is missing.
- The bounded metric-attribute allow-list; identifiers, paths and free text
  never become metric attributes, and unknown values become ``"other"``.
- Missing measurements stay missing rather than becoming zero.
- In-memory export of a counter, a measurement, a log record and the resource
  attributes (service name, version, role; no process id).
- A failing exporter/provider never raises into the caller and is logged at
  debug without leaking its exception text.
- Bounded flush/shutdown on process exit.
"""

from __future__ import annotations

import builtins
import importlib
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from snodo.infrastructure import telemetry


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


def _in_memory_exporters():
    try:
        from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    except Exception as exc:
        pytest.skip(f"optional telemetry packages unavailable: {exc}")
    log_exporter_cls = _in_memory_log_exporter_class()
    if log_exporter_cls is None:
        pytest.skip("in-memory OpenTelemetry log exporter is unavailable")
    return InMemoryMetricReader(), log_exporter_cls()


def _enable_in_memory(monkeypatch, role: str = "task"):
    _require_otel()
    reader, log_exporter = _in_memory_exporters()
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
                found[metric.name] = (resource_metrics, metric)
    return found


def _snodo_version() -> str:
    from snodo.version import __version__

    return __version__


class TestDisabledByDefault:
    def test_disabled_no_ops_and_imports_nothing(self, monkeypatch):
        imported: list[str] = []
        real_import = builtins.__import__

        def guarded_import(name, *args, **kwargs):
            if name == "opentelemetry" or name.startswith("opentelemetry."):
                imported.append(name)
                raise AssertionError(f"unexpected import {name}")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", guarded_import)

        assert telemetry.init_telemetry("task") is False
        assert telemetry.is_enabled() is False
        telemetry.record_counter("snodo.counter", 1, {"outcome": "completed"})
        telemetry.increment_counter("snodo.counter")
        telemetry.record_measurement("snodo.measurement", 12.5, "ms")
        telemetry.record_duration("snodo.duration", 12.5)
        telemetry.record_tokens("snodo.tokens", 10, "input")
        telemetry.record_cost("snodo.cost", 0.01)
        telemetry.record_log("task.completed", {"task_id": "task_1"})
        telemetry.flush_telemetry()
        telemetry.shutdown_telemetry()

        assert imported == []

    def test_import_and_calls_while_disabled_load_no_otel_module(self):
        repo_root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env.pop(telemetry.OTEL_ENDPOINT_ENV, None)
        script = (
            "import sys, threading\n"
            "from snodo.infrastructure import telemetry\n"
            "before = threading.active_count()\n"
            "assert telemetry.init_telemetry('task') is False\n"
            "telemetry.record_counter('snodo.counter', 1, {'outcome': 'completed'})\n"
            "telemetry.record_measurement('snodo.latency', 1.0, 'ms')\n"
            "telemetry.record_log('task.completed', {'task_id': 'task_1'})\n"
            "telemetry.flush_telemetry()\n"
            "telemetry.shutdown_telemetry()\n"
            "assert threading.active_count() == before\n"
            "loaded = [m for m in sys.modules if m == 'opentelemetry' or m.startswith('opentelemetry.')]\n"
            "assert not loaded, loaded\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_endpoint_required_even_with_packages_present(self, monkeypatch):
        reader, log_exporter = _in_memory_exporters()
        assert telemetry.init_telemetry(
            "task", metric_reader=reader, log_exporter=log_exporter
        ) is False
        assert telemetry.is_enabled() is False
        telemetry.record_counter("snodo.counter", 1)
        telemetry.record_measurement("snodo.latency", 1.0)
        telemetry.record_log("task.completed", {"task_id": "task_1"})
        telemetry.flush_telemetry()
        assert reader.get_metrics_data() is None
        assert log_exporter.get_finished_logs() == ()

    def test_endpoint_set_without_packages_is_disabled(self, monkeypatch, caplog):
        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        real_import = builtins.__import__
        attempted: list[str] = []

        def blocking_import(name, *args, **kwargs):
            if name == "opentelemetry" or name.startswith("opentelemetry."):
                attempted.append(name)
                raise ImportError(f"blocked {name}")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", blocking_import)
        with caplog.at_level(logging.DEBUG, logger="snodo.infrastructure.telemetry"):
            assert telemetry.init_telemetry("task") is False
            telemetry.record_counter("snodo.counter", 1)
            telemetry.record_measurement("snodo.latency", 1.0)
            telemetry.record_log("task.completed", {"task_id": "task_1"})
            telemetry.flush_telemetry()
            telemetry.shutdown_telemetry()

        assert attempted
        assert telemetry.is_enabled() is False
        assert any(record.levelno == logging.DEBUG for record in caplog.records)


class TestAttributeAllowList:
    def test_allowed_keys_are_kept_and_identifiers_are_rejected(self):
        raw = {
            "outcome": "completed",
            "halt_type": "blocker",
            "validator_name": "quality",
            "verdict": "pass",
            "model": "claude-sonnet-4-20250514",
            "provider": "anthropic",
            "token_kind": "input",
            "phase": "post",
            "role": "plan runner",
            # Identifiers, paths, descriptions and free text must never pass.
            "task_id": "task_123",
            "job_id": "j_123",
            "plan_id": "plan-1",
            "queue": "release",
            "wave": 1,
            "attempt": 2,
            "session_id": "sess_1",
            "project_id": "proj_1",
            "recon_id": "recon_1",
            "path": "/home/operator/secret/file.py",
            "description": "free text",
            "error": "traceback text",
            "justification": "because",
            "prompt": "do the secret thing",
        }
        sanitized = telemetry.sanitize_metric_attributes(raw)
        assert set(sanitized) == set(telemetry.ALLOWED_ATTRIBUTE_VALUES)
        assert sanitized == {
            "outcome": "completed",
            "halt_type": "blocker",
            "validator_name": "quality",
            "verdict": "pass",
            "model": "claude",
            "provider": "anthropic",
            "token_kind": "input",
            "phase": "post",
            "role": "plan_runner",
        }
        for forbidden in (
            "task_id", "job_id", "plan_id", "queue", "wave", "attempt",
            "session_id", "project_id", "recon_id", "path", "description",
            "error", "justification", "prompt",
        ):
            assert forbidden not in sanitized

    def test_values_outside_documented_sets_become_other(self):
        unknown = {
            key: "definitely-not-an-allowed-value"
            for key in telemetry.ALLOWED_ATTRIBUTE_VALUES
        }
        sanitized = telemetry.sanitize_metric_attributes(unknown)
        assert set(sanitized) == set(telemetry.ALLOWED_ATTRIBUTE_VALUES)
        assert set(sanitized.values()) == {"other"}

    def test_model_family_normalisation_and_other(self):
        assert telemetry.sanitize_metric_attributes({"model": "gpt-4o"}) == {"model": "gpt"}
        assert telemetry.sanitize_metric_attributes({"model": "openai/gpt-4o-mini"}) == {"model": "gpt"}
        assert telemetry.sanitize_metric_attributes({"model": "deepseek-chat"}) == {"model": "deepseek"}
        assert telemetry.sanitize_metric_attributes({"model": "mystery-model"}) == {"model": "other"}

    def test_none_and_non_mapping_attributes_are_ignored(self):
        assert telemetry.sanitize_metric_attributes(None) == {}
        assert telemetry.sanitize_metric_attributes(["outcome", "completed"]) == {}
        assert telemetry.sanitize_metric_attributes({"outcome": None}) == {}


class TestInMemoryExport:
    def test_counter_measurement_and_log_are_exported(self, monkeypatch):
        reader, log_exporter = _enable_in_memory(monkeypatch, role="task")

        telemetry.record_counter(
            "snodo.tasks.completed",
            2,
            {
                "outcome": "completed",
                "validator_name": "quality",
                "model": "claude-sonnet-4-20250514",
                "provider": "anthropic",
                "role": "task",
                "task_id": "task_123",
                "path": "/home/operator/project/src/a.py",
                "description": "task description",
            },
        )
        telemetry.record_measurement(
            "snodo.turn.duration", 12.5, "ms", {"phase": "post", "job_id": "j_123"}
        )
        telemetry.record_log(
            "task.completed",
            {
                "task_id": "task_123",
                "job_id": "j_123",
                "path": "src/a.py",
                "justification": "all validators passed",
            },
        )
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        assert "snodo.tasks.completed" in metrics
        resource_metrics, counter = metrics["snodo.tasks.completed"]
        points = counter.data.data_points
        assert len(points) == 1
        assert points[0].value == 2
        assert points[0].attributes == {
            "outcome": "completed",
            "validator_name": "quality",
            "model": "claude",
            "provider": "anthropic",
            "role": "task",
        }
        for forbidden in ("task_id", "path", "description", "job_id"):
            assert forbidden not in points[0].attributes

        _, histogram = metrics["snodo.turn.duration"]
        assert histogram.unit == "ms"
        histogram_point = histogram.data.data_points[0]
        assert histogram_point.count == 1
        assert histogram_point.sum == 12.5
        assert histogram_point.attributes == {"phase": "post"}

        assert dict(resource_metrics.resource.attributes) == {
            "service.name": "snodo",
            "service.version": _snodo_version(),
            "snodo.role": "task",
        }
        assert all("pid" not in key.lower() for key in resource_metrics.resource.attributes)

        finished = log_exporter.get_finished_logs()
        assert len(finished) == 1
        log_record = finished[0].log_record
        assert log_record.event_name == "task.completed"
        assert log_record.body == "task.completed"
        assert log_record.attributes == {
            "task_id": "task_123",
            "job_id": "j_123",
            "path": "src/a.py",
            "justification": "all validators passed",
        }
        assert dict(finished[0].resource.attributes) == {
            "service.name": "snodo",
            "service.version": _snodo_version(),
            "snodo.role": "task",
        }

    def test_unknown_attribute_values_are_exported_as_other(self, monkeypatch):
        reader, _ = _enable_in_memory(monkeypatch)
        telemetry.record_counter(
            "snodo.unknown.values",
            1,
            {
                key: "outside-the-documented-set"
                for key in telemetry.ALLOWED_ATTRIBUTE_VALUES
            },
        )
        telemetry.flush_telemetry()

        _, counter = _metrics_by_name(reader)["snodo.unknown.values"]
        attributes = counter.data.data_points[0].attributes
        assert set(attributes) == set(telemetry.ALLOWED_ATTRIBUTE_VALUES)
        assert set(attributes.values()) == {"other"}

    def test_missing_measurements_stay_missing(self, monkeypatch):
        reader, _ = _enable_in_memory(monkeypatch)
        telemetry.record_counter("snodo.missing.counter", None)
        telemetry.record_measurement("snodo.missing.measurement", None, "ms")
        telemetry.record_duration("snodo.missing.duration", None)
        telemetry.record_tokens("snodo.missing.tokens", None)
        telemetry.record_cost("snodo.missing.cost", None)
        telemetry.record_tokens("snodo.zero.tokens", 0, "input")
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        assert "snodo.missing.counter" not in metrics
        assert "snodo.missing.measurement" not in metrics
        assert "snodo.missing.duration" not in metrics
        assert "snodo.missing.tokens" not in metrics
        assert "snodo.missing.cost" not in metrics
        # A measured zero is real and is preserved.
        assert "snodo.zero.tokens" in metrics
        _, zero = metrics["snodo.zero.tokens"]
        assert zero.data.data_points[0].sum == 0
        assert zero.data.data_points[0].count == 1
        assert zero.data.data_points[0].attributes == {"token_kind": "input"}

    def test_convenience_measurements_are_exported(self, monkeypatch):
        reader, _ = _enable_in_memory(monkeypatch)
        telemetry.record_duration("snodo.duration", 25.0, {"phase": "pre"})
        telemetry.record_tokens("snodo.tokens", 40, "output", {"role": "coder"})
        telemetry.record_cost("snodo.cost", 0.125, {"provider": "openai"})
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        _, duration = metrics["snodo.duration"]
        assert duration.unit == "ms"
        assert duration.data.data_points[0].sum == 25.0
        _, tokens = metrics["snodo.tokens"]
        assert tokens.unit == "{token}"
        assert tokens.data.data_points[0].sum == 40
        assert tokens.data.data_points[0].attributes == {
            "role": "coder",
            "token_kind": "output",
        }
        _, cost = metrics["snodo.cost"]
        assert cost.unit == "USD"
        assert cost.data.data_points[0].sum == 0.125


class TestFailureIsolation:
    def test_failing_provider_never_raises_and_logs_debug_safely(self, monkeypatch, caplog):
        _require_otel()
        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        secret = "Bearer super-secret-token"

        class ExplodingInstrument:
            def add(self, *args, **kwargs):
                raise RuntimeError(secret)

            def record(self, *args, **kwargs):
                raise RuntimeError(secret)

        class ExplodingMeter:
            def create_counter(self, *args, **kwargs):
                return ExplodingInstrument()

            def create_histogram(self, *args, **kwargs):
                return ExplodingInstrument()

        class ExplodingOtelLogger:
            def emit(self, *args, **kwargs):
                raise RuntimeError(secret)

        class ExplodingProvider:
            def __init__(self, label):
                self.label = label

            def get_meter(self, *args):
                return ExplodingMeter()

            def get_logger(self, *args):
                return ExplodingOtelLogger()

            def force_flush(self, timeout_millis=None):
                raise RuntimeError(secret)

            def shutdown(self, timeout_millis=None):
                raise RuntimeError(secret)

        with caplog.at_level(logging.DEBUG, logger="snodo.infrastructure.telemetry"):
            assert telemetry.init_telemetry(
                "task",
                meter_provider=ExplodingProvider("metrics"),
                logger_provider=ExplodingProvider("logs"),
            ) is True
            telemetry.record_counter("snodo.counter", 1, {"outcome": "completed"})
            telemetry.record_measurement("snodo.measurement", 1.0, "ms")
            telemetry.record_log("task.completed", {"task_id": "task_1"})
            telemetry.flush_telemetry()
            telemetry.shutdown_telemetry()

        assert telemetry.is_enabled() is False
        debug_messages = [
            record.getMessage()
            for record in caplog.records
            if record.levelno == logging.DEBUG
        ]
        assert debug_messages
        assert all(secret not in message for message in debug_messages)

    def test_failing_log_exporter_never_raises(self, monkeypatch, caplog):
        _require_otel()
        from opentelemetry.sdk.metrics.export import InMemoryMetricReader

        class FailingExporter:
            def export(self, batch):
                raise RuntimeError("collector refused export")

            def shutdown(self, timeout_millis=0, **kwargs):
                raise RuntimeError("collector refused shutdown")

            def force_flush(self, timeout_millis=0):
                raise RuntimeError("collector refused flush")

        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        with caplog.at_level(logging.DEBUG, logger="snodo.infrastructure.telemetry"):
            assert telemetry.init_telemetry(
                "task",
                metric_reader=InMemoryMetricReader(),
                log_exporter=FailingExporter(),
            ) is True
            telemetry.record_log("task.completed", {"task_id": "task_1"})
            telemetry.flush_telemetry()
            telemetry.shutdown_telemetry()
        assert telemetry.is_enabled() is False

    def test_invalid_arguments_are_swallowed(self, monkeypatch):
        reader, _ = _enable_in_memory(monkeypatch)
        telemetry.record_counter("", 1)
        telemetry.record_counter("snodo.counter", True)
        telemetry.record_measurement("snodo.measurement", "not-a-number")
        telemetry.record_measurement("snodo.measurement", float("nan"))
        telemetry.record_measurement("snodo.measurement", float("inf"))
        telemetry.record_log("", {"task_id": "task_1"})
        telemetry.record_log("task.completed", "not-a-mapping")
        telemetry.flush_telemetry()
        assert reader.get_metrics_data() is None


class TestExitLifecycle:
    def test_atexit_flushes_and_shuts_down_with_bounded_wait(self, monkeypatch):
        _require_otel()
        registered = []
        monkeypatch.setattr(
            telemetry.atexit,
            "register",
            lambda fn, *args, **kwargs: registered.append(fn) or fn,
        )
        monkeypatch.setattr(telemetry.atexit, "unregister", lambda fn: None)
        calls = []

        class RecordingInstrument:
            def add(self, *args, **kwargs):
                return None

            def record(self, *args, **kwargs):
                return None

        class RecordingMeter:
            def create_counter(self, *args, **kwargs):
                return RecordingInstrument()

            def create_histogram(self, *args, **kwargs):
                return RecordingInstrument()

        class RecordingOtelLogger:
            def emit(self, *args, **kwargs):
                return None

        class RecordingProvider:
            def __init__(self, label):
                self.label = label

            def get_meter(self, *args):
                return RecordingMeter()

            def get_logger(self, *args):
                return RecordingOtelLogger()

            def force_flush(self, timeout_millis=None):
                calls.append(("flush", self.label, timeout_millis))
                return True

            def shutdown(self, timeout_millis=None):
                calls.append(("shutdown", self.label, timeout_millis))

        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        assert telemetry.init_telemetry(
            "plan runner",
            meter_provider=RecordingProvider("metrics"),
            logger_provider=RecordingProvider("logs"),
        ) is True
        assert registered, "normal process exit must register a flush/shutdown hook"
        assert len(registered) == 1

        registered[0]()  # simulate normal process exit

        assert telemetry.is_enabled() is False
        assert ("flush", "logs", telemetry.SHUTDOWN_TIMEOUT_MILLIS) in calls
        assert ("shutdown", "logs", telemetry.SHUTDOWN_TIMEOUT_MILLIS) in calls
        assert ("flush", "metrics", telemetry.SHUTDOWN_TIMEOUT_MILLIS) in calls
        assert ("shutdown", "metrics", telemetry.SHUTDOWN_TIMEOUT_MILLIS) in calls
        assert all(isinstance(timeout, int) and 0 < timeout <= 5000 for _, _, timeout in calls)
        assert telemetry.SHUTDOWN_TIMEOUT_MILLIS <= 5000

        registered[0]()  # a second invocation is a safe no-op
        assert len(calls) == 4

    def test_shutdown_timeout_is_capped(self, monkeypatch):
        _require_otel()
        calls = []

        class MinimalLogger:
            def emit(self, *args, **kwargs):
                return None

        class MinimalMeter:
            def create_counter(self, *args, **kwargs):
                return None

            def create_histogram(self, *args, **kwargs):
                return None

        class Provider:
            def get_meter(self, *args):
                return MinimalMeter()

            def get_logger(self, *args):
                return MinimalLogger()

            def force_flush(self, timeout_millis=None):
                calls.append(("flush", timeout_millis))
                return True

            def shutdown(self, timeout_millis=None):
                calls.append(("shutdown", timeout_millis))

        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        assert telemetry.init_telemetry(
            "task", meter_provider=Provider(), logger_provider=Provider()
        ) is True
        telemetry.shutdown_telemetry(999_999)

        assert calls
        assert all(0 < timeout <= telemetry.SHUTDOWN_TIMEOUT_MILLIS for _, timeout in calls)
