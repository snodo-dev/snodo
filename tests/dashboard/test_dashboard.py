"""Tests for the surviving Now dashboard entry point and shared data provider."""

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest


@pytest.fixture
def temp_project():
    """Create a temporary project with a minimal valid protocol."""
    root = Path(tempfile.mkdtemp())
    snodo_dir = root / ".snodo"
    (snodo_dir / "jobs").mkdir(parents=True)
    (snodo_dir / "protocol.yml").write_text(
        'protocol_id: "test"\n'
        'name: "Test Protocol"\n'
        'version: "1.0.0"\n'
        'modes:\n'
        '  - mode_id: "producer"\n'
        '    name: "Producer"\n'
        '    tools: ["edit"]\n'
        '    validators: ["security"]\n'
        '    transitions: {}\n'
        'validators:\n'
        '  - validator_id: "security"\n'
        '    validator_type: "security"\n'
        '    evaluation_phase: "pre_execute"\n'
        '    criteria: ["check"]\n'
        'disagreement_policy: "unanimous"\n'
        'initial_mode: "producer"\n'
        'global_constraints: []\n'
    )
    return root


class TestRunDashboard:
    """The CLI entry point launches the single, Now-first app."""

    def test_run_dashboard_creates_and_runs_app(self):
        with patch("snodo.dashboard.now_app.NowApp") as mock_app:
            from snodo.dashboard.app import run_dashboard

            run_dashboard("/tmp/test")

        mock_app.assert_called_once_with(project_root="/tmp/test")
        mock_app.return_value.run.assert_called_once()

    def test_run_dashboard_passes_multiple_project_roots(self):
        roots = ["/tmp/first", "/tmp/second"]
        with patch("snodo.dashboard.now_app.NowApp") as mock_app:
            from snodo.dashboard.app import run_dashboard

            run_dashboard(project_root=roots[0], project_roots=roots)

        mock_app.assert_called_once_with(project_root=roots[0], project_roots=roots)
        mock_app.return_value.run.assert_called_once()

    def test_run_dashboard_default_project_root(self):
        with patch("snodo.dashboard.now_app.NowApp") as mock_app:
            from snodo.dashboard.app import run_dashboard

            run_dashboard()

        mock_app.assert_called_once_with(project_root=None)
        mock_app.return_value.run.assert_called_once()


class TestDashboardDataProvider:
    """Characterize provider reads still used by the new and web dashboards."""

    def test_get_protocol_and_sessions(self, temp_project):
        from snodo.dashboard.providers import DashboardDataProvider

        provider = DashboardDataProvider(str(temp_project))
        protocol = provider.get_protocol()
        assert protocol is not None
        assert protocol.protocol_id == "test"
        assert isinstance(provider.get_sessions(), list)

    def test_get_session_detail_not_found(self, temp_project):
        from snodo.dashboard.providers import DashboardDataProvider

        assert DashboardDataProvider(str(temp_project)).get_session_detail("missing") is None

    def test_get_all_events_reads_tail_not_whole_log(self, temp_project, monkeypatch):
        """Viewer reads stay bounded and do not verify the full audit chain."""
        from snodo.dashboard.providers import DashboardDataProvider

        ts = datetime.now(UTC).isoformat()
        lines = [
            json.dumps({
                "sequence": i,
                "timestamp": ts,
                "event_type": "validate",
                "project_id": "p_test",
                "data": {"op": "validate", "task_ref": f"task_{i % 10}", "phase": "post_execute"},
                "previous_hash": "0" * 64,
                "event_hash": "1" * 64,
            })
            for i in range(5000)
        ]
        (temp_project / ".snodo" / "audit.log").write_text("\n".join(lines) + "\n")

        import snodo.infrastructure.audit as audit_mod

        def fail_if_constructed(*args, **kwargs):
            raise AssertionError("viewer must not construct an AuditLog")

        monkeypatch.setattr(audit_mod.AuditLog, "__init__", fail_if_constructed)
        events = DashboardDataProvider(str(temp_project)).get_all_events(limit=20)
        assert [event.sequence for event in events] == list(range(4980, 5000))

    def test_get_job_log_reads_tail_not_whole_file(self, temp_project):
        """A displayed log is a bounded tail, even when stdout is large."""
        from snodo.dashboard.providers import DashboardDataProvider

        job_dir = temp_project / ".snodo" / "jobs" / "job_big"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(json.dumps({"task_id": "task_1"}))
        (job_dir / "state.json").write_text(json.dumps({"status": "completed", "created_at": 1.0}))
        stdout = job_dir / "stdout.log"
        stdout.write_text("FIRSTLINE\n" + "".join(("x" * 180 + "\n") for _ in range(10000)) + "LASTLINE\n")

        log = DashboardDataProvider(str(temp_project)).get_job_log("sess_1", "plan:task_1", "job_big")
        assert "LASTLINE" in log
        assert "FIRSTLINE" not in log
        assert len(log) < 1024 * 1024
        assert stdout.stat().st_size > 1024 * 1024

    def test_get_jobs_lists_every_job_with_its_task(self, temp_project):
        """Job listings retain task identity without filtering sibling jobs."""
        from snodo.dashboard.providers import DashboardDataProvider

        for job_id, task_id in [("job_a1", "task_a"), ("job_b1", "task_b"), ("job_b2", "task_b")]:
            job_dir = temp_project / ".snodo" / "jobs" / job_id
            job_dir.mkdir()
            (job_dir / "task.json").write_text(json.dumps({"task_id": task_id}))
            (job_dir / "state.json").write_text(json.dumps({"status": "completed", "created_at": 1.0}))

        jobs = DashboardDataProvider(str(temp_project)).get_jobs("sess_1")
        assert {job["job_id"]: job["task_ref"] for job in jobs} == {
            "job_a1": "task_a", "job_b1": "task_b", "job_b2": "task_b",
        }


class TestDashboardCliCommand:
    """The CLI validates project state and reports dashboard launch failures."""

    def test_cli_dashboard_command_launches_app(self, tmp_path, monkeypatch):
        from snodo.cli.commands import dashboard_cmd

        (tmp_path / ".snodo").mkdir()
        monkeypatch.chdir(tmp_path)
        launched = []
        monkeypatch.setattr("snodo.dashboard.app.run_dashboard", lambda *, project_root: launched.append(project_root))

        assert dashboard_cmd.dashboard_command(object()) == 0
        assert launched == [str(tmp_path)]

    def test_no_snodo_dir_returns_error(self, tmp_path, monkeypatch, capsys):
        from snodo.cli.commands.dashboard_cmd import dashboard_command

        monkeypatch.chdir(tmp_path)
        assert dashboard_command(object()) == 1
        assert "Not a snodo project" in capsys.readouterr().err

    @pytest.mark.parametrize("failure", [ImportError("missing textual"), RuntimeError("broken")])
    def test_handles_dashboard_launch_errors(self, tmp_path, monkeypatch, capsys, failure):
        from snodo.cli.commands import dashboard_cmd

        (tmp_path / ".snodo").mkdir()
        monkeypatch.chdir(tmp_path)

        def fail(**kwargs):
            raise failure

        monkeypatch.setattr("snodo.dashboard.app.run_dashboard", fail)
        assert dashboard_cmd.dashboard_command(object()) == 1
        assert "Error: Dashboard" in capsys.readouterr().err

    def test_cli_dashboard_command(self, tmp_path, monkeypatch):
        from snodo.cli.main import main

        (tmp_path / ".snodo").mkdir()
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("snodo.dashboard.app.run_dashboard", lambda **kwargs: None)
        assert main(argv=["dashboard", "--cli"]) == 0

    def test_snop_entry_calls_dashboard_and_propagates_exit_code(self, monkeypatch):
        from snodo.cli.commands import dashboard_cmd

        called = []
        monkeypatch.setattr(dashboard_cmd, "dashboard_command", lambda args: called.append(args) or 7)
        with pytest.raises(SystemExit) as exc_info:
            dashboard_cmd.snop_entry()
        assert exc_info.value.code == 7
        assert len(called) == 1
