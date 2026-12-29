"""Tests for the job wrapper subprocess module.

FILE: tests/jobs/test_wrapper.py

Unit tests for _save_state, _load_state, and main() in snodo/jobs/wrapper.py.
"""

import json
import os
import sys
from unittest.mock import patch

import pytest
from snodo.jobs import JobManager
from snodo.jobs.wrapper import _load_state, _save_state, main

# === _save_state / _load_state Tests ===

class TestSaveState:
    def test_save_creates_state_json(self, tmp_path):
        """_save_state writes state.json to job_dir."""
        state = {"status": "queued", "pid": None}
        _save_state(str(tmp_path), state)

        state_path = tmp_path / "state.json"
        assert state_path.exists()

    def test_save_state_content_is_valid_json(self, tmp_path):
        """_save_state writes valid JSON with expected keys."""
        state = {"status": "running", "pid": 12345, "started_at": 1700000000.0}
        _save_state(str(tmp_path), state)

        with open(tmp_path / "state.json") as f:
            loaded = json.load(f)

        assert loaded["status"] == "running"
        assert loaded["pid"] == 12345
        assert loaded["started_at"] == 1700000000.0

    def test_save_state_atomic_no_tmp_left(self, tmp_path):
        """_save_state uses atomic rename, leaving no .tmp file."""
        _save_state(str(tmp_path), {"status": "queued"})

        assert not (tmp_path / "state.json.tmp").exists()
        assert (tmp_path / "state.json").exists()

    def test_save_state_overwrites_existing(self, tmp_path):
        """_save_state overwrites a previously saved state."""
        _save_state(str(tmp_path), {"status": "queued"})
        _save_state(str(tmp_path), {"status": "running"})

        with open(tmp_path / "state.json") as f:
            loaded = json.load(f)

        assert loaded["status"] == "running"


class TestLoadState:
    def test_load_state_round_trip(self, tmp_path):
        """_load_state returns exactly what _save_state wrote."""
        original = {"status": "completed", "exit_code": 0, "pid": 999}
        _save_state(str(tmp_path), original)
        loaded = _load_state(str(tmp_path))

        assert loaded == original

    def test_load_state_missing_file_raises(self, tmp_path):
        """_load_state raises FileNotFoundError for missing state.json."""
        with pytest.raises(FileNotFoundError):
            _load_state(str(tmp_path))


# === main() Tests ===

class TestMain:
    def _prepare_job_dir(self, tmp_path, initial_state=None):
        """Helper: create a job_dir with state.json and return its path."""
        if initial_state is None:
            initial_state = {"status": "queued", "pid": None}
        _save_state(str(tmp_path), initial_state)
        return str(tmp_path)

    @pytest.mark.parametrize(
        ("task_data", "plan_job"),
        [
            ({"queue_run": True, "task_id": "j_queue", "description": "Run queue"}, True),
            ({"task_id": "task_one", "description": "A single task"}, False),
        ],
    )
    def test_job_marker_preserves_inline_queue_tasks_only(
        self, tmp_path, task_data, plan_job, monkeypatch
    ):
        """Queue task runs avoid adopting the enclosing job identity."""
        job_dir = self._prepare_job_dir(tmp_path)
        (tmp_path / "task.json").write_text(json.dumps(task_data))
        if plan_job:
            monkeypatch.setenv("SNODO_PLAN_JOB", "1")
        else:
            monkeypatch.delenv("SNODO_PLAN_JOB", raising=False)

        def capture_environment(*_args, **_kwargs):
            assert os.environ.get("SNODO_PLAN_JOB") == ("1" if plan_job else None)
            return type("Proc", (), {"returncode": 0})()

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run", side_effect=capture_environment):
                with pytest.raises(SystemExit):
                    main()

    def test_too_few_args_exits_with_code_2(self, capsys):
        """main() prints usage and exits 2 when fewer than 3 args."""
        with patch.object(sys, "argv", ["wrapper"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2

        captured = capsys.readouterr()
        assert "Usage" in captured.err

    def test_too_few_args_just_job_dir(self, capsys):
        """main() prints usage and exits 2 when only job_dir given."""
        with patch.object(sys, "argv", ["wrapper", "/some/dir"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2

    @patch("snodo.jobs.wrapper.time")
    def test_successful_cli_run(self, mock_time, tmp_path):
        """main() marks status=completed and exit_code=0 on success."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 0
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 0
        mock_run.assert_called_once_with(
            [sys.executable, "-m", "snodo", "run", "task"], check=False
        )

        state = _load_state(job_dir)
        assert state["status"] == "completed"
        assert state["exit_code"] == 0
        assert state["completed_at"] == 1700000000.0

    @patch("snodo.jobs.wrapper.time")
    def test_cli_returns_nonzero(self, mock_time, tmp_path):
        """main() marks status=failed when CLI returns non-zero int."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 1
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 1

        state = _load_state(job_dir)
        assert state["status"] == "failed"
        assert state["exit_code"] == 1

    @patch("snodo.jobs.wrapper.time")
    def test_cli_returns_non_int(self, mock_time, tmp_path):
        """main() treats non-int return as exit_code=0 (success)."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 0
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 0

        state = _load_state(job_dir)
        assert state["status"] == "completed"
        assert state["exit_code"] == 0

    @patch("snodo.jobs.wrapper.time")
    def test_system_exit_with_int_code(self, mock_time, tmp_path):
        """main() captures non-zero subprocess returncode as failure."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 3
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 3

        state = _load_state(job_dir)
        assert state["status"] == "failed"
        assert state["exit_code"] == 3

    @patch("snodo.jobs.wrapper.time")
    def test_system_exit_with_zero_code(self, mock_time, tmp_path):
        """main() treats subprocess returncode 0 as success."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 0
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 0

        state = _load_state(job_dir)
        assert state["status"] == "completed"
        assert state["exit_code"] == 0

    @patch("snodo.jobs.wrapper.time")
    def test_system_exit_with_non_int_code(self, mock_time, tmp_path):
        """main() treats a non-zero subprocess returncode as failure."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 1
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 1

        state = _load_state(job_dir)
        assert state["status"] == "failed"
        assert state["exit_code"] == 1

    @patch("snodo.jobs.wrapper.time")
    def test_generic_exception(self, mock_time, tmp_path, capsys):
        """main() catches generic exceptions, marks failed, prints error."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run", side_effect=RuntimeError("boom")):
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 1

        captured = capsys.readouterr()
        assert "Job wrapper error: boom" in captured.err

        state = _load_state(job_dir)
        assert state["status"] == "failed"
        assert state["exit_code"] == 1

    @patch("snodo.jobs.wrapper.time")
    def test_cancelled_status_preserved(self, mock_time, tmp_path):
        """A real cancel() remains terminal through the wrapper finalizer."""
        mock_time.time.return_value = 1700000000.0
        project_root = tmp_path / "project"
        jobs_dir = project_root / ".snodo" / "jobs"
        jobs_dir.mkdir(parents=True)
        job_path = jobs_dir / "j_cancel"
        job_path.mkdir()
        job_dir = str(job_path)
        self._prepare_job_dir(job_path, {"status": "running", "pid": 12345})

        def cancel_during_run(*_args, **_kwargs):
            """Simulate cancellation while the child command is running."""
            with patch("snodo.jobs.os.kill"):
                JobManager(str(project_root)).cancel("j_cancel")
            return type("Proc", (), {"returncode": 0})()

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run", side_effect=cancel_during_run):
                with pytest.raises(SystemExit) as exc_info:
                    main()

        assert exc_info.value.code == 0

        state = _load_state(job_dir)
        assert state["status"] == "cancelled"
        assert state.get("exit_code") is None
        assert "completed_at" in state

    @patch("snodo.jobs.wrapper.time")
    def test_reconciled_terminal_exit_code_is_preserved(self, mock_time, tmp_path):
        """A reconcile failure and its exit code survive the wrapper finalizer."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path, {
            "status": "running", "pid": None, "exit_code": None,
        })

        def reconcile_during_run(*_args, **_kwargs):
            _save_state(job_dir, {
                "status": "failed", "pid": os.getpid(), "exit_code": -1,
                "completed_at": 1700000000.0,
            })
            return type("Proc", (), {"returncode": 0})()

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run", side_effect=reconcile_during_run):
                with pytest.raises(SystemExit):
                    main()

        state = _load_state(job_dir)
        assert state["status"] == "failed"
        assert state["exit_code"] == -1

    @patch("snodo.jobs.wrapper.time")
    def test_running_state_set_with_pid(self, mock_time, tmp_path):
        """main() sets status=running, pid, and started_at before calling CLI."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        states_during_run = []

        def capture_state(cmd, check=False):
            """Capture state as seen during CLI execution."""
            states_during_run.append(_load_state(job_dir))
            return type("Proc", (), {"returncode": 0})()

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
            with patch("snodo.jobs.wrapper.subprocess.run", side_effect=capture_state):
                with pytest.raises(SystemExit):
                    main()

        assert len(states_during_run) == 1
        running_state = states_during_run[0]
        assert running_state["status"] == "running"
        assert running_state["pid"] == os.getpid()
        assert running_state["started_at"] == 1700000000.0

    @patch("snodo.jobs.wrapper.time")
    def test_argv_passed_to_cli(self, mock_time, tmp_path):
        """main() passes everything after job_dir as argv to the CLI subprocess."""
        mock_time.time.return_value = 1700000000.0
        job_dir = self._prepare_job_dir(tmp_path)

        with patch.object(sys, "argv", ["wrapper", job_dir, "run", "my task", "--mock", "--verbose"]):
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = 0
                with pytest.raises(SystemExit):
                    main()

        mock_run.assert_called_once_with(
            [sys.executable, "-m", "snodo", "run", "my task", "--mock", "--verbose"],
            check=False,
        )


# === Telemetry Tests ===

class TestWrapperTelemetry:
    def _guard_wrapper_env(self, monkeypatch):
        for name in (
            "SNODO_JOB_ID",
            "SNODO_PROJECT_ROOT",
            "SNODO_WORKTREE_PATH",
            "SNODO_PLAN_JOB",
            "SNODO_TASK_PLAN",
            "SNODO_TASK_PLAN_WAVE",
            "SNODO_PLAN_TRIGGER",
            "SNODO_PLAN_QUEUE",
            "SNODO_BENCHMARK",
        ):
            monkeypatch.setenv(name, "")

    def _prepare_job_dir(self, tmp_path, initial_state=None):
        if initial_state is None:
            initial_state = {"status": "queued", "pid": None, "job_type": "task"}
        _save_state(str(tmp_path), initial_state)
        return str(tmp_path)

    def _metrics_by_name(self, reader):
        data = reader.get_metrics_data()
        if data is None:
            return {}
        found = {}
        for resource_metrics in data.resource_metrics:
            for scope_metrics in resource_metrics.scope_metrics:
                for metric in scope_metrics.metrics:
                    found[metric.name] = (resource_metrics, metric)
        return found

    def _in_memory_log_exporter_class(self):
        import importlib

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

    def _enable_in_memory(self, monkeypatch, roles):
        from snodo.infrastructure import telemetry

        try:
            from opentelemetry.sdk.metrics.export import InMemoryMetricReader
        except Exception as exc:
            pytest.skip(f"optional telemetry packages unavailable: {exc}")
        log_exporter_cls = self._in_memory_log_exporter_class()
        if log_exporter_cls is None:
            pytest.skip("in-memory OpenTelemetry log exporter is unavailable")

        reader = InMemoryMetricReader()
        log_exporter = log_exporter_cls()
        real_init = telemetry.init_telemetry

        def init_with_exporters(role, **kwargs):
            roles.append(role)
            return real_init(
                role, metric_reader=reader, log_exporter=log_exporter
            )

        telemetry.shutdown_telemetry()
        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        monkeypatch.setattr(telemetry, "init_telemetry", init_with_exporters)
        return telemetry, reader, log_exporter

    def _run_wrapper(self, job_dir, returncode, times=(1700000000.0, 1700000002.5)):
        with patch("snodo.jobs.wrapper.time") as mock_time:
            mock_time.time.side_effect = list(times)
            with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
                mock_run.return_value.returncode = returncode
                with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
                    with pytest.raises(SystemExit) as exc_info:
                        main()
        return exc_info.value.code

    def test_disabled_wrapper_behavior_unchanged_and_imports_no_otel(
        self, tmp_path, monkeypatch
    ):
        """With telemetry disabled the wrapper behaves as before and loads nothing."""
        from snodo.infrastructure import telemetry

        self._guard_wrapper_env(monkeypatch)
        telemetry.shutdown_telemetry()
        monkeypatch.delenv(telemetry.OTEL_ENDPOINT_ENV, raising=False)
        job_dir = self._prepare_job_dir(tmp_path)
        (tmp_path / "task.json").write_text(
            json.dumps({"task_id": "task_disabled", "task_plan": "plan-a"})
        )
        before = {
            name for name in sys.modules
            if name == "opentelemetry" or name.startswith("opentelemetry.")
        }
        had_audit_module = "snodo.infrastructure.telemetry_audit" in sys.modules

        code = self._run_wrapper(job_dir, returncode=0)

        assert code == 0
        state = _load_state(job_dir)
        assert state["status"] == "completed"
        assert state["exit_code"] == 0
        assert telemetry.is_enabled() is False
        after = {
            name for name in sys.modules
            if name == "opentelemetry" or name.startswith("opentelemetry.")
        }
        assert after == before
        if not had_audit_module:
            assert "snodo.infrastructure.telemetry_audit" not in sys.modules

    def test_enabled_completion_records_counter_duration_and_log(
        self, tmp_path, monkeypatch
    ):
        roles = []
        self._guard_wrapper_env(monkeypatch)
        telemetry, reader, log_exporter = self._enable_in_memory(monkeypatch, roles)
        try:
            job_dir = self._prepare_job_dir(tmp_path)
            (tmp_path / "task.json").write_text(
                json.dumps({
                    "task_id": "task_telemetry",
                    "task_plan": "plan-telemetry",
                    "task_wave": 2,
                    "description": "secret task text /home/operator/private.py",
                })
            )

            code = self._run_wrapper(
                job_dir, returncode=0, times=(1700000000.0, 1700000002.5)
            )

            assert code == 0
            assert roles == ["job wrapper"]
            state = _load_state(job_dir)
            assert state["status"] == "completed"
            assert state["exit_code"] == 0

            metrics = self._metrics_by_name(reader)
            assert "snodo.jobs.task.finished" in metrics
            resource_metrics, counter = metrics["snodo.jobs.task.finished"]
            points = counter.data.data_points
            assert len(points) == 1
            assert points[0].value == 1
            assert points[0].attributes == {
                "role": "job_wrapper",
                "outcome": "completed",
            }
            assert dict(resource_metrics.resource.attributes)["snodo.role"] == "job wrapper"

            assert "snodo.jobs.task.duration" in metrics
            _, duration = metrics["snodo.jobs.task.duration"]
            assert duration.unit == "ms"
            duration_point = duration.data.data_points[0]
            assert duration_point.count == 1
            assert duration_point.sum == pytest.approx(2500.0)
            assert duration_point.attributes == {
                "role": "job_wrapper",
                "outcome": "completed",
            }

            finished = log_exporter.get_finished_logs()
            assert len(finished) == 1
            log_record = finished[0].log_record
            assert log_record.event_name == "job.finished"
            attributes = dict(log_record.attributes)
            assert attributes["job_id"] == os.path.basename(job_dir)
            assert attributes["plan"] == "plan-telemetry"
            assert attributes["task"] == "task_telemetry"
            assert attributes["wave"] == 2
            assert attributes["status"] == "completed"
            assert attributes["exit_code"] == 0
            assert "description" not in attributes
            assert "worktree_path" not in attributes
            assert "secret" not in str(attributes)
            assert "private.py" not in str(attributes)
        finally:
            telemetry.shutdown_telemetry()

    def test_enabled_failure_records_counter_duration_and_log(
        self, tmp_path, monkeypatch
    ):
        roles = []
        self._guard_wrapper_env(monkeypatch)
        telemetry, reader, log_exporter = self._enable_in_memory(monkeypatch, roles)
        try:
            job_dir = self._prepare_job_dir(
                tmp_path, {"status": "queued", "pid": None, "job_type": "plan"}
            )
            (tmp_path / "task.json").write_text(
                json.dumps({
                    "plan_name": "plan-failure",
                    "task_id": "plan-task",
                    "wave": 3,
                })
            )

            code = self._run_wrapper(
                job_dir, returncode=1, times=(1700000000.0, 1700000000.25)
            )

            assert code == 1
            assert roles == ["job wrapper"]
            state = _load_state(job_dir)
            assert state["status"] == "failed"
            assert state["exit_code"] == 1

            metrics = self._metrics_by_name(reader)
            assert "snodo.jobs.plan.finished" in metrics
            _, counter = metrics["snodo.jobs.plan.finished"]
            point = counter.data.data_points[0]
            assert point.value == 1
            assert point.attributes == {
                "role": "job_wrapper",
                "outcome": "failed",
            }

            _, duration = metrics["snodo.jobs.plan.duration"]
            assert duration.data.data_points[0].sum == pytest.approx(250.0)

            finished = log_exporter.get_finished_logs()
            assert len(finished) == 1
            attributes = dict(finished[0].log_record.attributes)
            assert attributes["job_id"] == os.path.basename(job_dir)
            assert attributes["plan"] == "plan-failure"
            assert attributes["task"] == "plan-task"
            assert attributes["wave"] == 3
            assert attributes["status"] == "failed"
            assert attributes["exit_code"] == 1
        finally:
            telemetry.shutdown_telemetry()

    def test_terminal_state_written_elsewhere_records_nothing(
        self, tmp_path, monkeypatch
    ):
        roles = []
        self._guard_wrapper_env(monkeypatch)
        telemetry, reader, log_exporter = self._enable_in_memory(monkeypatch, roles)
        try:
            job_dir = self._prepare_job_dir(
                tmp_path, {"status": "running", "pid": None, "exit_code": None}
            )

            def reconcile_during_run(*_args, **_kwargs):
                _save_state(job_dir, {
                    "status": "failed",
                    "pid": os.getpid(),
                    "exit_code": -1,
                    "completed_at": 1700000000.0,
                })
                return type("Proc", (), {"returncode": 0})()

            with patch("snodo.jobs.wrapper.time") as mock_time:
                mock_time.time.return_value = 1700000000.0
                with patch(
                    "snodo.jobs.wrapper.subprocess.run",
                    side_effect=reconcile_during_run,
                ):
                    with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
                        with pytest.raises(SystemExit):
                            main()

            state = _load_state(job_dir)
            assert state["status"] == "failed"
            assert state["exit_code"] == -1
            assert self._metrics_by_name(reader) == {}
            assert log_exporter.get_finished_logs() == ()
        finally:
            telemetry.shutdown_telemetry()

    def test_failing_exporter_leaves_state_and_exit_code_untouched(
        self, tmp_path, monkeypatch
    ):
        from snodo.infrastructure import telemetry

        try:
            from opentelemetry.sdk.metrics.export import InMemoryMetricReader
        except Exception as exc:
            pytest.skip(f"optional telemetry packages unavailable: {exc}")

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
            def get_meter(self, *args, **kwargs):
                return ExplodingMeter()

            def get_logger(self, *args, **kwargs):
                return ExplodingOtelLogger()

            def force_flush(self, *args, **kwargs):
                raise RuntimeError(secret)

            def shutdown(self, *args, **kwargs):
                raise RuntimeError(secret)

        real_init = telemetry.init_telemetry

        def init_with_failing_exporters(role, **kwargs):
            return real_init(
                role,
                metric_reader=InMemoryMetricReader(),
                meter_provider=ExplodingProvider(),
                logger_provider=ExplodingProvider(),
            )

        self._guard_wrapper_env(monkeypatch)
        telemetry.shutdown_telemetry()
        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        monkeypatch.setattr(telemetry, "init_telemetry", init_with_failing_exporters)
        try:
            job_dir = self._prepare_job_dir(tmp_path)
            (tmp_path / "task.json").write_text(
                json.dumps({"task_id": "task_failing_exporter"})
            )

            code = self._run_wrapper(
                job_dir, returncode=0, times=(1700000000.0, 1700000001.0)
            )

            assert code == 0
            state = _load_state(job_dir)
            assert state["status"] == "completed"
            assert state["exit_code"] == 0
            assert "error" not in state
        finally:
            telemetry.shutdown_telemetry()

    def test_telemetry_exceptions_never_change_exit_code_or_state(
        self, tmp_path, monkeypatch
    ):
        from snodo.infrastructure import telemetry

        def fail(*_args, **_kwargs):
            raise RuntimeError("telemetry unavailable")

        self._guard_wrapper_env(monkeypatch)
        telemetry.shutdown_telemetry()
        monkeypatch.setenv(telemetry.OTEL_ENDPOINT_ENV, "http://collector.invalid:4318")
        for name in (
            "init_telemetry",
            "is_enabled",
            "record_counter",
            "record_duration",
            "record_log",
            "flush_telemetry",
        ):
            monkeypatch.setattr(telemetry, name, fail)
        try:
            job_dir = self._prepare_job_dir(tmp_path)
            code = self._run_wrapper(job_dir, returncode=1, times=(1700000000.0, 1700000001.0))
            assert code == 1
            state = _load_state(job_dir)
            assert state["status"] == "failed"
            assert state["exit_code"] == 1
        finally:
            monkeypatch.undo()
            telemetry.shutdown_telemetry()

    def test_enabled_start_registers_audit_listener(self, tmp_path, monkeypatch):
        import types

        roles = []
        self._guard_wrapper_env(monkeypatch)
        telemetry, _reader, _log_exporter = self._enable_in_memory(monkeypatch, roles)
        called = []
        fake_module = types.ModuleType("snodo.infrastructure.telemetry_audit")

        def register_audit_listener():
            called.append(True)

        fake_module.register_audit_listener = register_audit_listener
        import snodo.infrastructure as infrastructure

        monkeypatch.setitem(
            sys.modules, "snodo.infrastructure.telemetry_audit", fake_module
        )
        monkeypatch.setattr(
            infrastructure, "telemetry_audit", fake_module, raising=False
        )
        try:
            job_dir = self._prepare_job_dir(tmp_path)
            code = self._run_wrapper(job_dir, returncode=0)
            assert code == 0
            assert called == [True]
        finally:
            telemetry.shutdown_telemetry()


# === Final-state Liveness Tests ===

class TestWrapperFinalLiveness:
    def _job_path(self, tmp_path, initial_state=None):
        project_root = tmp_path / "project"
        job_path = project_root / ".snodo" / "jobs" / "j_final"
        job_path.mkdir(parents=True)
        if initial_state is None:
            initial_state = {"status": "queued", "pid": None}
        _save_state(str(job_path), initial_state)
        return project_root, str(job_path)

    def _run(self, job_dir, returncode):
        with patch("snodo.jobs.wrapper.subprocess.run") as mock_run:
            mock_run.return_value.returncode = returncode
            with patch.object(sys, "argv", ["wrapper", job_dir, "run", "task"]):
                with pytest.raises(SystemExit) as exc_info:
                    main()
        return exc_info.value.code

    @pytest.mark.parametrize(
        ("returncode", "status"),
        [(0, "completed"), (1, "failed"), (2, "unmerged")],
    )
    def test_reports_after_final_write_with_project_root(
        self, tmp_path, returncode, status
    ):
        project_root, job_dir = self._job_path(tmp_path)
        seen = []

        def note_transition(root, *, force=False, **_kwargs):
            seen.append({
                "root": root,
                "force": force,
                "status": _load_state(job_dir)["status"],
            })

        with patch(
            "snodo.infrastructure.cloud_liveness.note_transition",
            side_effect=note_transition,
        ):
            code = self._run(job_dir, returncode)

        assert code == returncode
        assert _load_state(job_dir)["status"] == status
        assert seen == [{
            "root": str(project_root),
            "force": True,
            "status": status,
        }]

    def test_no_report_when_job_already_ended(self, tmp_path):
        _project_root, job_dir = self._job_path(
            tmp_path, {"status": "cancelled", "pid": None, "exit_code": None}
        )
        with patch(
            "snodo.infrastructure.cloud_liveness.note_transition"
        ) as note_transition:
            code = self._run(job_dir, 0)

        assert code == 0
        assert _load_state(job_dir)["status"] == "cancelled"
        note_transition.assert_not_called()

    def test_failing_report_leaves_state_and_exit_code_unchanged(self, tmp_path):
        _project_root, job_dir = self._job_path(tmp_path)
        with patch(
            "snodo.infrastructure.cloud_liveness.note_transition",
            side_effect=RuntimeError("liveness unavailable"),
        ):
            code = self._run(job_dir, 1)

        assert code == 1
        state = _load_state(job_dir)
        assert state["status"] == "failed"
        assert state["exit_code"] == 1
