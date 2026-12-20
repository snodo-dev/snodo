"""Telemetry emitted from usage records (Fixes #1922).

A usage record is created once and persisted to both the job and the task
state file. These tests prove the telemetry facade sees exactly one set of
measurements per record, before either file write, with missing values left
out rather than recorded as zero. Provider-reported and estimated costs are
separated by metric name.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from snodo.infrastructure import telemetry
from snodo.infrastructure.usage_tracker import (
    UsageTracker,
    record_inplace_coder_run,
)

TOKENS = "snodo.usage.tokens"
COST_PROVIDER = "snodo.usage.cost.provider"
COST_ESTIMATE = "snodo.usage.cost.estimate"
DURATION = "snodo.usage.duration"
CALLS = "snodo.usage.calls"


@pytest.fixture(autouse=True)
def _reset_telemetry(monkeypatch):
    telemetry.shutdown_telemetry()
    monkeypatch.delenv(telemetry.OTEL_ENDPOINT_ENV, raising=False)
    yield
    telemetry.shutdown_telemetry()


def _require_otel() -> None:
    try:
        telemetry._import_otel()
    except Exception as exc:  # pragma: no cover - only without the extra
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
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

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


def _points(metric):
    return list(metric.data.data_points)


def _setup_job_dir(project_root: Path, job_id: str) -> Path:
    job_dir = project_root / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(json.dumps({"job_id": job_id, "usage": []}))
    return job_dir


def _setup_task_dir(project_root: Path, task_id: str) -> Path:
    task_dir = project_root / ".snodo" / "tasks" / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "state.json").write_text(json.dumps({"task_id": task_id, "usage": []}))
    return task_dir


def _usage_counts(project_root: Path, job_id: str, task_id: str) -> tuple[int, int]:
    job_state = json.loads(
        (project_root / ".snodo" / "jobs" / job_id / "state.json").read_text()
    )
    task_state = json.loads(
        (project_root / ".snodo" / "tasks" / task_id / "state.json").read_text()
    )
    return len(job_state.get("usage", [])), len(task_state.get("usage", []))


class TestLiteLLMUsageTelemetry:
    def test_one_set_of_measurements_for_both_state_files(self, tmp_path, monkeypatch):
        reader, log_exporter = _enable_in_memory(monkeypatch)
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_01"
        task_id = "task_usage_telemetry_01"
        _setup_job_dir(tmp_path, job_id)
        _setup_task_dir(tmp_path, task_id)
        monkeypatch.setenv("SNODO_JOB_ID", job_id)

        response = SimpleNamespace(
            usage=SimpleNamespace(
                prompt_tokens=100,
                completion_tokens=40,
                cache_read_input_tokens=7,
                cache_creation_input_tokens=3,
            ),
            _hidden_params={"response_cost": 0.012},
        )
        tracker = UsageTracker()
        tracker.log_success_event(
            {
                "model": "gpt-4o",
                "custom_llm_provider": "openai",
                "metadata": {"job_id": job_id, "task_id": task_id, "role": "coder"},
            },
            response,
            100.0,
            101.5,
        )

        assert _usage_counts(tmp_path, job_id, task_id) == (1, 1)
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        token_points = _points(metrics[TOKENS])
        by_kind = {point.attributes["token_kind"]: point for point in token_points}
        assert set(by_kind) == {"input", "output", "cache_read", "cache_write", "total"}
        assert by_kind["input"].sum == 100
        assert by_kind["input"].count == 1
        assert by_kind["output"].sum == 40
        assert by_kind["output"].count == 1
        assert by_kind["cache_read"].sum == 7
        assert by_kind["cache_write"].sum == 3
        assert by_kind["total"].sum == 140
        assert by_kind["total"].count == 1
        for point in token_points:
            assert point.attributes["model"] == "gpt"
            assert point.attributes["provider"] == "openai"

        assert COST_PROVIDER in metrics
        assert COST_ESTIMATE not in metrics
        cost_points = _points(metrics[COST_PROVIDER])
        assert len(cost_points) == 1
        assert cost_points[0].sum == pytest.approx(0.012)
        assert cost_points[0].count == 1
        assert cost_points[0].attributes == {"model": "gpt", "provider": "openai"}

        duration_points = _points(metrics[DURATION])
        assert len(duration_points) == 1
        assert duration_points[0].sum == 1500.0
        assert duration_points[0].count == 1

        call_points = _points(metrics[CALLS])
        assert len(call_points) == 1
        assert call_points[0].value == 1
        assert call_points[0].attributes == {
            "model": "gpt",
            "provider": "openai",
            "outcome": "success",
        }

        logs = log_exporter.get_finished_logs()
        assert len(logs) == 1
        fields = logs[0].log_record.attributes
        assert fields["job_id"] == job_id
        assert fields["task_id"] == task_id
        assert fields["role"] == "coder"
        assert fields["outcome"] == "success"
        assert fields["model"] == "gpt-4o"
        assert fields["provider"] == "openai"
        assert "prompt" not in fields
        assert "completion" not in fields
        assert "error_class" not in fields

    def test_estimated_cost_uses_separate_metric(self, tmp_path, monkeypatch):
        reader, _ = _enable_in_memory(monkeypatch)
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_est"
        _setup_job_dir(tmp_path, job_id)
        monkeypatch.setenv("SNODO_JOB_ID", job_id)

        response = SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
            model="served",
        )
        with mock.patch(
            "snodo.infrastructure.model_catalog.lookup",
            return_value={
                "input_cost": 1.0,
                "output_cost": 2.0,
                "cost_unit": "per_1m",
            },
        ):
            UsageTracker().log_success_event(
                {"model": "gpt-4o", "metadata": {"job_id": job_id}},
                response,
                1.0,
                2.0,
            )
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        assert COST_ESTIMATE in metrics
        assert COST_PROVIDER not in metrics
        points = _points(metrics[COST_ESTIMATE])
        assert len(points) == 1
        assert points[0].sum == pytest.approx(10 * 1e-6 + 5 * 2e-6)
        assert points[0].count == 1

    def test_record_without_cost_or_usage_produces_no_such_measurements(
        self, tmp_path, monkeypatch
    ):
        reader, log_exporter = _enable_in_memory(monkeypatch)
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_empty"
        _setup_job_dir(tmp_path, job_id)
        monkeypatch.setenv("SNODO_JOB_ID", job_id)

        response = SimpleNamespace(model="served")
        with mock.patch("snodo.infrastructure.model_catalog.lookup", return_value={}):
            UsageTracker().log_success_event(
                {"model": "asked", "metadata": {"job_id": job_id}},
                response,
                None,
                None,
            )
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        assert TOKENS not in metrics
        assert COST_PROVIDER not in metrics
        assert COST_ESTIMATE not in metrics
        assert DURATION not in metrics
        assert CALLS in metrics
        assert _points(metrics[CALLS])[0].value == 1

        logs = log_exporter.get_finished_logs()
        assert len(logs) == 1
        fields = logs[0].log_record.attributes
        assert fields["job_id"] == job_id
        assert fields["role"] == "unknown"

    def test_failed_call_logs_only_error_class_not_message(self, tmp_path, monkeypatch):
        reader, log_exporter = _enable_in_memory(monkeypatch)
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_err"
        _setup_job_dir(tmp_path, job_id)
        monkeypatch.setenv("SNODO_JOB_ID", job_id)

        error = TimeoutError("secret prompt completion text")
        UsageTracker().log_failure_event(
            {
                "model": "gpt-4o",
                "custom_llm_provider": "openai",
                "metadata": {"job_id": job_id, "role": "coder"},
            },
            error,
            1.0,
            1.25,
        )
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        call_point = _points(metrics[CALLS])[0]
        assert call_point.attributes["outcome"] == "error"
        logs = log_exporter.get_finished_logs()
        assert len(logs) == 1
        fields = logs[0].log_record.attributes
        assert fields["error_class"] == "TimeoutError"
        assert fields["outcome"] == "error"
        assert all("secret" not in str(value) for value in fields.values())


class TestInPlaceCoderUsageTelemetry:
    def test_inplace_usage_emits_once_before_both_writes(self, tmp_path, monkeypatch):
        reader, log_exporter = _enable_in_memory(monkeypatch)
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_inplace"
        task_id = "task_usage_telemetry_inplace"
        _setup_job_dir(tmp_path, job_id)
        _setup_task_dir(tmp_path, task_id)

        record_inplace_coder_run(
            coder="opencode-cli",
            model="asked-model",
            duration_ms=42.5,
            job_id=job_id,
            task_id=task_id,
            usage={
                "input_tokens": 20,
                "output_tokens": 8,
                "reasoning_tokens": 2,
                "cache_read_tokens": 4,
                "cache_write_tokens": 1,
                "cost": 0.25,
                "provider": "anthropic",
                "served_model": "claude-sonnet-4-5",
            },
        )

        assert _usage_counts(tmp_path, job_id, task_id) == (1, 1)
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        by_kind = {
            point.attributes["token_kind"]: point for point in _points(metrics[TOKENS])
        }
        assert set(by_kind) == {
            "input", "output", "reasoning", "cache_read", "cache_write"
        }
        assert by_kind["input"].sum == 20
        assert by_kind["input"].count == 1
        assert by_kind["output"].sum == 8
        assert by_kind["reasoning"].sum == 2
        assert by_kind["cache_read"].sum == 4
        assert by_kind["cache_write"].sum == 1

        assert COST_PROVIDER in metrics
        assert _points(metrics[COST_PROVIDER])[0].sum == pytest.approx(0.25)
        assert _points(metrics[DURATION])[0].sum == 42.5
        call_points = _points(metrics[CALLS])
        assert len(call_points) == 1
        assert call_points[0].value == 1
        assert call_points[0].attributes == {
            "model": "claude",
            "provider": "anthropic",
            "outcome": "success",
        }

        logs = log_exporter.get_finished_logs()
        assert len(logs) == 1
        fields = logs[0].log_record.attributes
        assert fields["job_id"] == job_id
        assert fields["task_id"] == task_id
        assert fields["role"] == "coder"
        assert fields["coder"] == "opencode-cli"

    def test_inplace_record_without_cost_or_tokens_skips_them(self, tmp_path, monkeypatch):
        reader, _ = _enable_in_memory(monkeypatch)
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_inplace_empty"
        _setup_job_dir(tmp_path, job_id)

        record_inplace_coder_run(
            coder="agy",
            model="agy/gemini-3.7-flash",
            duration_ms=10.0,
            job_id=job_id,
        )
        telemetry.flush_telemetry()

        metrics = _metrics_by_name(reader)
        assert TOKENS not in metrics
        assert COST_PROVIDER not in metrics
        assert COST_ESTIMATE not in metrics
        assert _points(metrics[DURATION])[0].sum == 10.0
        assert _points(metrics[CALLS])[0].value == 1


class TestTelemetryIsolation:
    def test_disabled_telemetry_does_nothing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_disabled"
        task_id = "task_usage_telemetry_disabled"
        _setup_job_dir(tmp_path, job_id)
        _setup_task_dir(tmp_path, task_id)
        monkeypatch.setenv("SNODO_JOB_ID", job_id)

        def fail(*_args, **_kwargs):
            raise AssertionError("telemetry must not be called while disabled")

        for name in (
            "record_tokens",
            "record_cost",
            "record_duration",
            "record_counter",
            "record_log",
        ):
            monkeypatch.setattr(telemetry, name, fail)

        response = SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2),
            _hidden_params={"response_cost": 0.001},
        )
        UsageTracker().log_success_event(
            {"model": "gpt-4o", "metadata": {"job_id": job_id, "task_id": task_id}},
            response,
            1.0,
            2.0,
        )
        assert _usage_counts(tmp_path, job_id, task_id) == (1, 1)

    def test_telemetry_failure_never_blocks_usage_recording(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
        job_id = "j_usage_telemetry_failing"
        task_id = "task_usage_telemetry_failing"
        _setup_job_dir(tmp_path, job_id)
        _setup_task_dir(tmp_path, task_id)
        monkeypatch.setenv("SNODO_JOB_ID", job_id)

        def explode(*_args, **_kwargs):
            raise RuntimeError("telemetry down")

        monkeypatch.setattr(telemetry, "is_enabled", lambda: True)
        for name in (
            "record_tokens",
            "record_cost",
            "record_duration",
            "record_counter",
            "record_log",
        ):
            monkeypatch.setattr(telemetry, name, explode)

        response = SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2),
            _hidden_params={"response_cost": 0.001},
        )
        UsageTracker().log_success_event(
            {"model": "gpt-4o", "metadata": {"job_id": job_id, "task_id": task_id}},
            response,
            1.0,
            2.0,
        )
        record_inplace_coder_run(
            coder="agy",
            model="agy/gemini-3.7-flash",
            duration_ms=10.0,
            job_id=job_id,
            task_id=task_id,
        )
        assert _usage_counts(tmp_path, job_id, task_id) == (2, 2)
