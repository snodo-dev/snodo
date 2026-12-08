"""Tests for the TUI dashboard.

FILE: tests/dashboard/test_dashboard.py (Task 5.3)

Tests cover: CLI command, dashboard app structure, panel logic,
and entry point. Uses mocks to avoid requiring a real terminal.
"""

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

# === Fixtures ===

@pytest.fixture
def temp_project():
    """Create a temporary project with .snodo/ directory."""
    temp_dir = tempfile.mkdtemp()
    snodo_dir = Path(temp_dir) / ".snodo"
    snodo_dir.mkdir()

    # Create jobs directory
    (snodo_dir / "jobs").mkdir()

    # Create a minimal protocol
    protocol_file = snodo_dir / "protocol.yml"
    protocol_file.write_text(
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

    original_cwd = Path.cwd()
    try:
        os.chdir(temp_dir)
        yield Path(temp_dir)
    finally:
        os.chdir(original_cwd)


@pytest.fixture
def temp_no_snodo():
    """Create a temporary directory without .snodo/."""
    temp_dir = tempfile.mkdtemp()
    original_cwd = Path.cwd()
    try:
        os.chdir(temp_dir)
        yield Path(temp_dir)
    finally:
        os.chdir(original_cwd)


# === CLI Command Tests ===

class TestDashboardCommand:
    """Tests for dashboard_command()."""

    def test_no_snodo_dir_returns_error(self, temp_no_snodo, capsys):
        """Should error if no .snodo/ directory exists."""
        from snodo.cli.commands.dashboard_cmd import dashboard_command

        args = SimpleNamespace()
        result = dashboard_command(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "Not a snodo project" in captured.err

    @patch("snodo.dashboard.app.run_dashboard")
    def test_launches_dashboard(self, mock_run, temp_project):
        """Should launch dashboard when .snodo/ exists."""
        from snodo.cli.commands.dashboard_cmd import dashboard_command

        args = SimpleNamespace()
        result = dashboard_command(args)

        assert result == 0
        mock_run.assert_called_once()
        call_kwargs = mock_run.call_args[1]
        # Resolve symlinks for macOS /var -> /private/var
        assert Path(call_kwargs["project_root"]).resolve() == temp_project.resolve()

    @patch("snodo.dashboard.app.run_dashboard", side_effect=Exception("TUI failed"))
    def test_handles_runtime_error(self, mock_run, temp_project, capsys):
        """Should catch and report runtime errors."""
        from snodo.cli.commands.dashboard_cmd import dashboard_command

        args = SimpleNamespace()
        result = dashboard_command(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "Dashboard failed" in captured.err

    def test_handles_import_error(self, temp_project, capsys):
        """Should report missing textual dependency."""
        from snodo.cli.commands.dashboard_cmd import dashboard_command

        with patch.dict(sys.modules, {"snodo.dashboard.app": None}):
            with patch(
                "snodo.cli.commands.dashboard_cmd.dashboard_command",
                wraps=dashboard_command,
            ):
                # Simulate ImportError by patching the import inside the function
                original_import = __builtins__.__import__ if hasattr(__builtins__, '__import__') else __import__

                def mock_import(name, *args, **kwargs):
                    if name == "snodo.dashboard.app":
                        raise ImportError("No module named 'textual'")
                    return original_import(name, *args, **kwargs)

                with patch("builtins.__import__", side_effect=mock_import):
                    args = SimpleNamespace()
                    result = dashboard_command(args)

                    assert result == 1
                    captured = capsys.readouterr()
                    assert "textual" in captured.err


class TestSnopEntry:
    """Tests for the snop entry point."""

    @patch("snodo.cli.commands.dashboard_cmd.dashboard_command", return_value=0)
    def test_snop_entry_calls_dashboard(self, mock_cmd):
        """snop_entry should call dashboard_command and exit."""
        from snodo.cli.commands.dashboard_cmd import snop_entry

        with pytest.raises(SystemExit) as exc_info:
            snop_entry()
        assert exc_info.value.code == 0
        mock_cmd.assert_called_once()

    @patch("snodo.cli.commands.dashboard_cmd.dashboard_command", return_value=1)
    def test_snop_entry_propagates_exit_code(self, mock_cmd):
        """snop_entry should propagate non-zero exit codes."""
        from snodo.cli.commands.dashboard_cmd import snop_entry

        with pytest.raises(SystemExit) as exc_info:
            snop_entry()
        assert exc_info.value.code == 1


# === CLI Integration Tests ===

class TestDashboardCLI:
    """Tests for the 'snodo dashboard' CLI command."""

    @patch("snodo.dashboard.app.run_dashboard")
    def test_cli_dashboard_command(self, mock_run, temp_project):
        """snodo dashboard should invoke dashboard_command."""
        from snodo.cli.main import main

        result = main(argv=["dashboard"])
        assert result == 0
        mock_run.assert_called_once()


# === App Structure Tests ===




class TestRunDashboard:
    """Tests for run_dashboard entry point."""

    def test_run_dashboard_creates_and_runs_app(self):
        """run_dashboard should create NowApp and call run()."""
        with patch("snodo.dashboard.now_app.NowApp") as MockApp:
            from snodo.dashboard.app import run_dashboard
            run_dashboard("/tmp/test")

        MockApp.assert_called_once_with(project_root="/tmp/test")
        MockApp.return_value.run.assert_called_once()

    def test_run_dashboard_default_project_root(self):
        """run_dashboard should pass None when no project_root given."""
        with patch("snodo.dashboard.now_app.NowApp") as MockApp:
            from snodo.dashboard.app import run_dashboard
            run_dashboard()

        MockApp.assert_called_once_with(project_root=None)
        MockApp.return_value.run.assert_called_once()


# === Characterization Tests ===

class TestDashboardDataProvider:
    """Characterization tests for DashboardDataProvider."""

    def test_get_protocol_and_sessions(self, temp_project):
        from snodo.dashboard.providers import DashboardDataProvider
        provider = DashboardDataProvider(str(temp_project))

        # Test protocol resolution
        protocol = provider.get_protocol()
        assert protocol is not None
        assert protocol.protocol_id == "test"

        # Test empty sessions list initially
        sessions = provider.get_sessions()
        assert isinstance(sessions, list)

    def test_get_session_detail_not_found(self, temp_project):
        from snodo.dashboard.providers import DashboardDataProvider
        provider = DashboardDataProvider(str(temp_project))

        detail = provider.get_session_detail("nonexistent_session")
        assert detail is None








# ---------------------------------------------------------------------------
# Read cost: a viewer read is bounded by the tail, not by the whole record
# ---------------------------------------------------------------------------

def _big_audit_log(root, n):
    """Write an *n*-event audit log. No valid chain: a viewer read must not
    need it, and a chain-constructing read would fail loudly here."""
    import json
    from datetime import datetime, UTC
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
        for i in range(n)
    ]
    (root / ".snodo" / "audit.log").write_text("".join(line + "\n" for line in lines))


class TestViewerReadsAreBounded:
    """A read-only viewer shows a tail; it must not parse the whole record."""

    def test_get_all_events_reads_tail_not_whole_log(self, temp_project, monkeypatch):
        """Showing the last twenty events reads a bounded tail and does not
        construct an AuditLog (which parses and hash-verifies every event).
        The hash chain is verified by `snodo audit verify`, not the viewer."""
        from snodo.dashboard.providers import DashboardDataProvider

        _big_audit_log(temp_project, 5000)
        provider = DashboardDataProvider(str(temp_project))

        import snodo.infrastructure.audit as audit_mod

        def _boom(*args, **kwargs):
            raise AssertionError(
                "get_all_events must not construct an AuditLog (full parse + chain verify)"
            )
        monkeypatch.setattr(audit_mod.AuditLog, "__init__", _boom)

        events = provider.get_all_events(limit=20)
        assert [e.sequence for e in events] == list(range(4980, 5000))

    def test_get_job_log_reads_tail_not_whole_file(self, temp_project):
        """A job with a very large stdout renders from a bounded tail; the pane
        shows a screenful, so the read never grows with the output length."""
        import json

        from snodo.dashboard.providers import DashboardDataProvider

        job_dir = temp_project / ".snodo" / "jobs" / "job_big"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"task_id": "task_1"}))
        (job_dir / "state.json").write_text(json.dumps({"status": "completed", "created_at": 1.0}))
        stdout = job_dir / "stdout.log"
        stdout.write_text("FIRSTLINE\n" + "".join(("x" * 180 + "\n") for _ in range(10000)) + "LASTLINE\n")

        provider = DashboardDataProvider(str(temp_project))
        log = provider.get_job_log("sess_1", "plan:task_1", "job_big")

        assert "LASTLINE" in log
        assert "FIRSTLINE" not in log
        assert len(log) < 1024 * 1024
        assert stdout.stat().st_size > 1024 * 1024  # the file itself is larger than what we read

    def test_get_jobs_lists_every_job_with_its_task(self, temp_project):
        """A job's identity includes its task — a column, not a filter."""
        import json

        from snodo.dashboard.providers import DashboardDataProvider

        for job_id, task_id in [("job_a1", "task_a"), ("job_b1", "task_b"), ("job_b2", "task_b")]:
            d = temp_project / ".snodo" / "jobs" / job_id
            d.mkdir(parents=True)
            (d / "task.json").write_text(json.dumps({"task_id": task_id}))
            (d / "state.json").write_text(json.dumps({"status": "completed", "created_at": 1.0}))

        provider = DashboardDataProvider(str(temp_project))
        jobs = provider.get_jobs("sess_1")
        assert {j["job_id"]: j["task_ref"] for j in jobs} == {
            "job_a1": "task_a", "job_b1": "task_b", "job_b2": "task_b",
        }
        assert {j["task_ref"] for j in jobs} == {"task_a", "task_b"}


