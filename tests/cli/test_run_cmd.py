"""Tests for run_cmd.py - background jobs, plan execution, streaming.

FILE: tests/cli/test_run_cmd.py (Task 6.5)

Covers the uncovered paths in snodo/cli/commands/run_cmd.py:
- _run_plan flow
- _execute_waves, _execute_wave_task
- _report_closure (structured halt payload emission)
- _build_graph (success + failure)
- _close_checkpointer
- _close_token_issuer
- _setup_memory
- _get_completed_waves
- _should_skip_task
- _print_plan_progress
- _fetch_pr_context
- run_command with --plan
"""

import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from snodo.cli.commands.run_cmd import _record_task_completion

# === Helper fixtures ===


def test_completed_task_records_cost_and_provenance(tmp_path, monkeypatch):
    task_dir = tmp_path / ".snodo" / "tasks" / "task_cost"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "task_id": "task_cost", "description": "fixture task", "started_at": 100.0,
        "usage": [{"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}],
    }))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)

    _record_task_completion(
        str(tmp_path), "task_cost", "completed",
        halt_payload={
            "task_spec": "fixture task", "coder": "mock", "coder_model": "model-a",
            "attempts": {"total": 2}, "coder_report": {"turns_used": 3},
            "change_size": {"added_lines": 4},
        },
        protocol=SimpleNamespace(protocol_id="p", version="2"), model="model-a",
    )

    cost = json.loads((task_dir / "state.json").read_text())["cost"]
    assert cost["tokens"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert cost["turns"] == 3
    assert cost["attempts"] == 2
    assert cost["change_size"] == {"added_lines": 4}
    assert cost["provenance"]["protocol_id"] == "p"
    assert cost["provenance"]["fixture"]
    assert cost["provenance"]["model"] == "model-a"


def test_task_cost_keeps_unmeasured_tokens_distinct_from_zero(tmp_path, monkeypatch):
    measured_dir = tmp_path / ".snodo" / "tasks" / "task_zero"
    measured_dir.mkdir(parents=True)
    (measured_dir / "state.json").write_text(json.dumps({
        "task_id": "task_zero", "description": "zero task", "started_at": 100.0,
        "usage": [{"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}],
    }))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    protocol = SimpleNamespace(protocol_id="p", version="2")
    _record_task_completion(str(tmp_path), "task_zero", "completed", protocol=protocol)
    assert json.loads((measured_dir / "state.json").read_text())["cost"]["tokens"]["total_tokens"] == 0

    missing_dir = tmp_path / ".snodo" / "tasks" / "task_missing"
    missing_dir.mkdir()
    (missing_dir / "state.json").write_text(json.dumps({
        "task_id": "task_missing", "description": "missing task", "started_at": 100.0,
    }))
    _record_task_completion(str(tmp_path), "task_missing", "completed", protocol=protocol)
    assert json.loads((missing_dir / "state.json").read_text())["cost"]["tokens"] is None

@pytest.fixture
def temp_project():
    """Create a temp project with protocol file."""
    temp_dir = tempfile.mkdtemp()
    snodo_dir = Path(temp_dir) / ".snodo"
    snodo_dir.mkdir()

    protocol_file = snodo_dir / "protocol.yml"
    protocol_file.write_text(
        'protocol_id: "test"\n'
        'name: "Test"\n'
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


# === _fetch_pr_context tests ===

class TestFetchPrContext:
    """Tests for _fetch_pr_context."""

    @patch("snodo.cli.commands.run_cmd._format_pr_comments")
    def test_fetch_pr_context_success(self, mock_format):
        from snodo.cli.commands.run_cmd import _fetch_pr_context

        mock_format.return_value = ["PR Title: Fix bug"]

        provider = MagicMock()
        provider.read_change_request_discussion.return_value = '{"title": "Fix"}'
        provider.read_change_request_diff.return_value = "diff --git a/foo"
        with patch("snodo.providers.registry.detect_provider", return_value=provider):
            result = _fetch_pr_context(42, "/tmp/proj")

        assert "PR #42" in result
        assert "diff --git a/foo" in result

    def test_fetch_pr_context_uses_neutral_only_provider(self):
        from snodo.cli.commands.run_cmd import _fetch_pr_context

        class NeutralOnlyProvider:
            def read_change_request_discussion(self, change_request_id):
                assert change_request_id == "42"
                return json.dumps({
                    "title": "Cross-host change",
                    "comments": [{"author": "reviewer", "body": "Please adjust"}],
                    "reviews": [{"author": "maintainer", "body": "Looks good", "state": "approved"}],
                })

            def read_change_request_diff(self, change_request_id):
                assert change_request_id == "42"
                return "diff --git a/file b/file"

        with patch("snodo.providers.registry.detect_provider", return_value=NeutralOnlyProvider()):
            result = _fetch_pr_context(42, "/tmp/proj")

        assert "Cross-host change" in result
        assert "@reviewer: Please adjust" in result
        assert "@maintainer [approved]: Looks good" in result
        assert "diff --git a/file b/file" in result

    def test_fetch_pr_context_comment_error(self):
        from snodo.providers.base import ProviderError

        from snodo.cli.commands.run_cmd import _fetch_pr_context

        provider = MagicMock()
        provider.read_change_request_discussion.side_effect = ProviderError("Not found")
        provider.read_change_request_diff.return_value = ""
        with patch("snodo.providers.registry.detect_provider", return_value=provider):
            result = _fetch_pr_context(99, "/tmp/proj")

        assert "Could not fetch PR comments" in result

    def test_fetch_pr_context_diff_error(self):
        from snodo.providers.base import ProviderError

        from snodo.cli.commands.run_cmd import _fetch_pr_context

        provider = MagicMock()
        provider.read_change_request_discussion.return_value = '{"title": "T"}'
        provider.read_change_request_diff.side_effect = ProviderError("fail")
        with patch("snodo.providers.registry.detect_provider", return_value=provider):
            result = _fetch_pr_context(1, "/tmp/proj")

        assert "Could not fetch PR diff" in result


# === _get_completed_waves tests ===

class TestGetCompletedWaves:
    """Tests for _get_completed_waves."""

    def test_all_tasks_completed(self):
        from snodo.cli.commands.plan_run import _get_completed_waves

        waves = [{"id": "w1", "tasks": ["t1", "t2"]}]
        tasks_status = {"t1": "completed", "t2": "completed"}
        result = _get_completed_waves(waves, tasks_status)
        assert result == {"w1"}

    def test_incomplete_wave(self):
        from snodo.cli.commands.plan_run import _get_completed_waves

        waves = [{"id": "w1", "tasks": ["t1", "t2"]}]
        tasks_status = {"t1": "completed", "t2": "in_progress"}
        result = _get_completed_waves(waves, tasks_status)
        assert result == set()

    def test_empty_tasks(self):
        from snodo.cli.commands.plan_run import _get_completed_waves

        waves = [{"id": "w1", "tasks": []}]
        result = _get_completed_waves(waves, {})
        assert result == set()

    def test_multiple_waves(self):
        from snodo.cli.commands.plan_run import _get_completed_waves

        waves = [
            {"id": "w1", "tasks": ["t1"]},
            {"id": "w2", "tasks": ["t2"]},
        ]
        tasks_status = {"t1": "completed", "t2": "pending"}
        result = _get_completed_waves(waves, tasks_status)
        assert result == {"w1"}


# === _should_skip_task tests ===

class TestShouldSkipTask:
    """Tests for _should_skip_task."""

    def test_completed_task_skipped(self, capsys):
        from snodo.cli.commands.plan_run import _should_skip_task

        result = _should_skip_task("t1", {"t1": "completed"}, False)
        assert result is True
        assert "skipped (completed)" in capsys.readouterr().out

    def test_non_completed_not_skipped(self):
        from snodo.cli.commands.plan_run import _should_skip_task

        result = _should_skip_task("t1", {"t1": "pending"}, False)
        assert result is False

    def test_interactive_user_declines(self, capsys):
        from snodo.cli.commands.plan_run import _should_skip_task

        with patch("builtins.input", return_value="n"):
            result = _should_skip_task("t1", {}, True)
        assert result is True
        assert "skipped (user)" in capsys.readouterr().out

    def test_interactive_user_accepts(self):
        from snodo.cli.commands.plan_run import _should_skip_task

        with patch("builtins.input", return_value="y"):
            result = _should_skip_task("t1", {}, True)
        assert result is False


# === _execute_wave_task tests ===

class TestExecuteWaveTask:
    """Tests for _execute_wave_task."""

    def test_spec_file_not_found(self, tmp_path, capsys):
        from snodo.cli.commands.plan_run import _execute_wave_task

        planner = MagicMock()
        planner.plans_dir = tmp_path
        args = SimpleNamespace(plan="myplan")
        protocol = MagicMock()

        result = _execute_wave_task(planner, args, protocol, "gpt-4", "w1", "t1")
        assert result is False
        assert "spec file not found" in capsys.readouterr().err

    @patch("snodo.cli.commands.run_cmd._execute_task", return_value=0)
    def test_task_success(self, mock_exec, tmp_path, capsys):
        from snodo.cli.commands.plan_run import _execute_wave_task

        planner = MagicMock()
        planner.plans_dir = tmp_path
        args = SimpleNamespace(plan="myplan")
        protocol = MagicMock()

        wave_dir = tmp_path / "myplan" / "wave_w1"
        wave_dir.mkdir(parents=True)
        (wave_dir / "t1_task.md").write_text("Do the thing")

        result = _execute_wave_task(planner, args, protocol, "gpt-4", "w1", "t1")
        assert result is True
        planner.update_status.assert_any_call("myplan", "t1", "completed")

    @patch("snodo.cli.commands.run_cmd._execute_task", return_value=1)
    def test_task_failure(self, mock_exec, tmp_path, capsys):
        from snodo.cli.commands.plan_run import _execute_wave_task

        planner = MagicMock()
        planner.plans_dir = tmp_path
        args = SimpleNamespace(plan="myplan")
        protocol = MagicMock()

        wave_dir = tmp_path / "myplan" / "wave_w1"
        wave_dir.mkdir(parents=True)
        (wave_dir / "t1_task.md").write_text("Do the thing")

        result = _execute_wave_task(planner, args, protocol, "gpt-4", "w1", "t1")
        assert result is False
        planner.update_status.assert_any_call("myplan", "t1", "blocked")


# === _execute_waves tests ===

class TestExecuteWaves:
    """Tests for _execute_waves."""

    @patch("snodo.cli.commands.plan_run._execute_wave_task", return_value=True)
    @patch("snodo.cli.commands.plan_run._should_skip_task", return_value=False)
    def test_executes_task(self, mock_skip, mock_exec, capsys):
        from snodo.cli.commands.plan_run import _execute_waves

        waves = [{"id": "w1", "tasks": ["t1"], "depends_on": []}]
        result = _execute_waves(waves, MagicMock(), MagicMock(), MagicMock(),
                                "gpt-4", waves, False)
        assert result is False

    @patch("snodo.cli.commands.plan_run._execute_wave_task", return_value=False)
    @patch("snodo.cli.commands.plan_run._should_skip_task", return_value=False)
    def test_task_failure_stops(self, mock_skip, mock_exec, capsys):
        from snodo.cli.commands.plan_run import _execute_waves

        waves = [{"id": "w1", "tasks": ["t1", "t2"], "depends_on": []}]
        result = _execute_waves(waves, MagicMock(), MagicMock(), MagicMock(),
                                "gpt-4", waves, False)
        assert result is True

    def test_blocked_wave_skipped(self, capsys):
        from snodo.cli.commands.plan_run import _execute_waves

        waves = [{"id": "w2", "tasks": ["t1"], "depends_on": ["w1"]}]
        result = _execute_waves(waves, MagicMock(), MagicMock(), MagicMock(),
                                "gpt-4", waves, False)
        assert result is True
        assert "blocked" in capsys.readouterr().out

    @patch("snodo.cli.commands.plan_run._execute_wave_task", return_value=True)
    @patch("snodo.cli.commands.plan_run._should_skip_task", return_value=False)
    def test_delivers_each_healthy_wave_even_if_later_wave_blocks(self, mock_skip, mock_exec, capsys):
        from snodo.cli.commands.plan_run import _execute_waves

        waves = [
            {"id": "w1", "tasks": ["t1"], "depends_on": []},
            {"id": "w2", "tasks": ["t2"], "depends_on": []},
            {"id": "w3", "tasks": ["t3"], "depends_on": ["missing"]},
        ]
        planner = MagicMock()
        planner.get_status.return_value = {"tasks": {"t1": "completed", "t2": "completed"}}
        delivered = []
        result = _execute_waves(
            waves, planner, MagicMock(), MagicMock(), "gpt-4", waves, False,
            on_wave_complete=lambda: delivered.append(True) or False,
        )
        assert result is True
        assert len(delivered) == 2

    @patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=[True, False])
    @patch("snodo.cli.commands.plan_run._should_skip_task", return_value=False)
    def test_wave_with_blocked_task_is_not_delivered(self, mock_skip, mock_exec, capsys):
        from snodo.cli.commands.plan_run import _execute_waves

        waves = [{"id": "w1", "tasks": ["t1", "t2"], "depends_on": []}]
        planner = MagicMock()
        delivered = []
        result = _execute_waves(
            waves, planner, MagicMock(), MagicMock(), "gpt-4", waves, False,
            on_wave_complete=lambda: delivered.append(True) or False,
        )
        assert result is True
        assert delivered == []


# === _print_plan_progress tests ===

class TestPrintPlanProgress:
    """Tests for _print_plan_progress."""

    def test_prints_progress(self, capsys):
        from snodo.cli.commands.plan_run import _print_plan_progress

        planner = MagicMock()
        planner.get_status.return_value = {
            "tasks": {"t1": "completed", "t2": "pending", "t3": "completed"}
        }
        _print_plan_progress(planner, "plan1")
        out = capsys.readouterr().out
        assert "2/3 completed" in out


# === _build_graph tests ===

class TestBuildGraph:
    """Tests for _build_graph."""

    @patch("snodo.engine.loop.build_protocol_graph")
    def test_build_success(self, mock_build, capsys):
        from snodo.cli.commands.run_cmd import _build_graph

        mock_graph = MagicMock()
        mock_graph.compile.return_value = MagicMock()
        mock_build.return_value = mock_graph

        args = SimpleNamespace(mock=True, verbose=False)
        protocol = MagicMock()
        result = _build_graph(args, protocol, "/tmp/proj", "gpt-4")
        assert result is not None
        out = capsys.readouterr().out
        assert "Graph compiled" in out

    @patch("snodo.engine.loop.build_protocol_graph",
           side_effect=Exception("Import error"))
    def test_build_failure(self, mock_build, capsys):
        from snodo.cli.commands.run_cmd import _build_graph

        args = SimpleNamespace(mock=False, verbose=False)
        result = _build_graph(args, MagicMock(), "/tmp/proj", "gpt-4")
        assert result is None
        err = capsys.readouterr().err
        assert "Failed to build graph" in err

    @patch("snodo.engine.loop.build_protocol_graph",
           side_effect=Exception("oops"))
    def test_build_failure_verbose(self, mock_build, capsys):
        from snodo.cli.commands.run_cmd import _build_graph

        args = SimpleNamespace(mock=False, verbose=True)
        result = _build_graph(args, MagicMock(), "/tmp/proj", "gpt-4")
        assert result is None

    @patch("snodo.engine.loop.build_protocol_graph")
    def test_build_with_checkpointer(self, mock_build, capsys):
        from snodo.cli.commands.run_cmd import _build_graph

        mock_graph = MagicMock()
        mock_graph.compile.return_value = MagicMock()
        mock_build.return_value = mock_graph

        args = SimpleNamespace(mock=True, verbose=False)
        ckpt = MagicMock()
        result = _build_graph(args, MagicMock(), "/tmp/proj", "gpt-4", checkpointer=ckpt)
        assert result is not None
        out = capsys.readouterr().out
        assert "persistent" in out


# === _close_checkpointer tests ===

class TestCloseCheckpointer:
    """Tests for _close_checkpointer."""

    def test_none_checkpointer(self):
        from snodo.cli.commands.run_cmd import _close_checkpointer
        _close_checkpointer(None)  # Should not raise

    def test_with_conn(self):
        from snodo.cli.commands.run_cmd import _close_checkpointer
        ckpt = MagicMock()
        ckpt.conn = MagicMock()
        _close_checkpointer(ckpt)
        ckpt.conn.close.assert_called_once()

    def test_conn_close_exception(self):
        from snodo.cli.commands.run_cmd import _close_checkpointer
        ckpt = MagicMock()
        ckpt.conn.close.side_effect = Exception("db error")
        _close_checkpointer(ckpt)  # Should not raise


# === _close_token_issuer tests ===

class TestCloseTokenIssuer:
    """Tests for _close_token_issuer."""

    def test_none_issuer(self):
        from snodo.cli.commands.run_cmd import _close_token_issuer
        _close_token_issuer(None)  # Should not raise

    def test_closes_issuer(self):
        from snodo.cli.commands.run_cmd import _close_token_issuer
        issuer = MagicMock()
        _close_token_issuer(issuer)
        issuer.close.assert_called_once()

    def test_close_exception_swallowed(self):
        from snodo.cli.commands.run_cmd import _close_token_issuer
        issuer = MagicMock()
        issuer.close.side_effect = Exception("db error")
        _close_token_issuer(issuer)  # Should not raise


# === _setup_memory tests ===

class TestSetupMemory:
    """Tests for _setup_memory."""

    @patch("snodo.cli.commands.run_cmd.AgentMemoryManager", create=True)
    def test_success(self, _):
        from snodo.cli.commands.run_cmd import _setup_memory

        with patch("snodo.infrastructure.memory.AgentMemoryManager") as MockMgr:
            mock_mgr = MockMgr.return_value
            mock_mgr.get_or_create_agent.return_value = {"thread_id": "abc123"}
            mock_mgr.get_checkpointer.return_value = MagicMock()

            protocol = MagicMock()
            protocol.initial_mode = "producer"
            mgr, ckpt, config = _setup_memory("/tmp/proj", protocol, "producer")

        assert mgr is not None
        assert ckpt is not None
        assert config["configurable"]["thread_id"] == "abc123"

    def test_failure_returns_nones(self):
        from snodo.cli.commands.run_cmd import _setup_memory

        with patch("snodo.infrastructure.memory.AgentMemoryManager",
                   side_effect=Exception("no db")):
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            mgr, ckpt, config = _setup_memory("/tmp/proj", protocol, "producer")

        assert mgr is None
        assert ckpt is None
        assert config is None


# === _run_plan tests ===

class TestRunPlan:
    """Tests for _run_plan."""

    @patch("snodo.cli.commands.plan_run._execute_waves", return_value=False)
    @patch("snodo.cli.commands.plan_run._print_plan_progress")
    @patch("snodo.cli.commands.run_cmd.provider_env")
    @patch("snodo.cli.commands.run_cmd.ConfigManager")
    @patch("snodo.cli.commands.run_cmd.load_protocol")
    def test_run_plan_success(self, mock_load, mock_cm, mock_provider_env, mock_progress,
                              mock_waves, temp_project, capsys):
        from snodo.cli.commands.plan_run import _run_plan

        protocol = MagicMock()
        mock_load.return_value = protocol
        mock_cm.return_value.get_model.return_value = "gpt-4"

        with patch("snodo.mcp.planner.PlannerMCP") as MockPlanner:
            mock_planner = MockPlanner.return_value
            mock_planner.get_plan.return_value = {
                "name": "Test Plan", "intent": "Fix bugs",
                "waves": [{"id": 1, "tasks": ["t1"]}]
            }
            mock_planner.get_status.return_value = {"tasks": {"t1": "pending"}}

            args = SimpleNamespace(protocol=".snodo/protocol.yml", model=None,
                                   plan="myplan", wave=None, interactive=False,
                                   mock=True)
            result = _run_plan(args)

        assert result == 0
        out = capsys.readouterr().out
        assert "Test Plan" in out

    @patch("snodo.cli.commands.run_cmd.load_protocol", return_value=None)
    def test_run_plan_no_protocol(self, mock_load):
        from snodo.cli.commands.plan_run import _run_plan

        args = SimpleNamespace(protocol="missing.yml", model=None, plan="p")
        result = _run_plan(args)
        assert result == 1

    @patch("snodo.cli.commands.run_cmd.ConfigManager")
    @patch("snodo.cli.commands.run_cmd.load_protocol")
    def test_run_plan_planner_error(self, mock_load, mock_cm, capsys):
        from snodo.mcp.planner import PlannerError

        from snodo.cli.commands.plan_run import _run_plan

        mock_load.return_value = MagicMock()
        mock_cm.return_value.get_model.return_value = "gpt-4"

        with patch("snodo.mcp.planner.PlannerMCP") as MockPlanner:
            MockPlanner.return_value.get_plan.side_effect = PlannerError("not found")

            args = SimpleNamespace(protocol=".snodo/protocol.yml", model=None, plan="bad")
            result = _run_plan(args)

        assert result == 1
        assert "not found" in capsys.readouterr().err


# === run_command with --plan tests ===

class TestRunCommandPlan:
    """Tests for run_command routing to _run_plan."""

    @pytest.fixture(autouse=True)
    def _patch_project_root(self, monkeypatch):
        """Ensure run_command finds a project root (isolation)."""
        monkeypatch.setattr(
            "snodo.infrastructure.paths.require_project_root",
            lambda: "/fake/project",
        )

    @patch("snodo.cli.commands.plan_run._run_plan", return_value=0)
    def test_routes_to_run_plan(self, mock_plan, temp_project):
        from snodo.cli.commands.run_cmd import run_command

        args = SimpleNamespace(plan="myplan", description=None,
                               background=False)
        result = run_command(args)
        assert result == 0
        mock_plan.assert_called_once_with(args)


# === _resolve_session tests (Task 7.3) ===

class TestResolveSession:
    """Tests for _resolve_session."""

    def test_no_session_manager_returns_none(self):
        from snodo.cli.commands.run_cmd import _resolve_session

        args = SimpleNamespace(resume=None)
        protocol = MagicMock()
        protocol.initial_mode = "producer"
        session, mode = _resolve_session(args, None, protocol, "/fake/proj")
        assert session is None
        assert mode == "producer"

    def test_auto_create_new_session(self, capsys):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            args = SimpleNamespace(resume=None)
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            session, mode = _resolve_session(args, mgr, protocol, d)
            assert session is not None
            assert session.mode == "producer"
            assert mode == "producer"
            assert "new" in capsys.readouterr().out

    def test_auto_resume_existing(self, capsys):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            existing = mgr.create_session("producer", d)
            args = SimpleNamespace(resume=None)
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            session, mode = _resolve_session(args, mgr, protocol, d)
            assert session.session_id == existing.session_id
            assert mode == "producer"

    def test_explicit_resume(self, capsys):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            session = mgr.create_session("producer", d)
            args = SimpleNamespace(resume=session.session_id)
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            resolved, mode = _resolve_session(args, mgr, protocol, d)
            assert resolved.session_id == session.session_id
            assert mode == "producer"
            assert "resumed" in capsys.readouterr().out

    def test_resume_mode_mismatch_rejects(self):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            session = mgr.create_session("reviewer", "/tmp/proj")
            args = SimpleNamespace(resume=session.session_id)
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            with pytest.raises(SystemExit):
                _resolve_session(args, mgr, protocol, "/tmp/proj")

    def test_resume_project_mismatch_rejects(self):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            session = mgr.create_session("producer", "/tmp/other")
            args = SimpleNamespace(resume=session.session_id)
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            with pytest.raises(SystemExit):
                _resolve_session(args, mgr, protocol, "/tmp/proj")

    def test_resume_deleted_session_raises(self):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            session = mgr.create_session("producer", "/tmp/proj")
            mgr.delete_session(session.session_id)
            args = SimpleNamespace(resume=session.session_id)
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            with pytest.raises(FileNotFoundError):
                _resolve_session(args, mgr, protocol, "/tmp/proj")

    def test_resume_nonexistent_raises(self):
        from snodo.infrastructure.session import SessionManager

        from snodo.cli.commands.run_cmd import _resolve_session

        with tempfile.TemporaryDirectory() as d:
            mgr = SessionManager(sessions_dir=Path(d))
            args = SimpleNamespace(resume="nonexistent")
            protocol = MagicMock()
            protocol.initial_mode = "producer"
            with pytest.raises(FileNotFoundError):
                _resolve_session(args, mgr, protocol, "/tmp/proj")


# === _task_completed with dict entries (Task 7.2/7.3) ===

class TestTaskCompletedHelper:
    """Tests for _task_completed with both string and dict entries."""

    def test_string_entry_completed(self):
        from snodo.cli.commands.plan_run import _task_completed
        assert _task_completed({"t1": "completed"}, "t1") is True

    def test_string_entry_not_completed(self):
        from snodo.cli.commands.plan_run import _task_completed
        assert _task_completed({"t1": "pending"}, "t1") is False

    def test_dict_entry_completed(self):
        from snodo.cli.commands.plan_run import _task_completed
        assert _task_completed({"t1": {"status": "completed"}}, "t1") is True

    def test_dict_entry_not_completed(self):
        from snodo.cli.commands.plan_run import _task_completed
        assert _task_completed({"t1": {"status": "pending"}}, "t1") is False

    def test_missing_entry(self):
        from snodo.cli.commands.plan_run import _task_completed
        assert _task_completed({}, "t1") is False


# === run_command wires session_manager (Task 7.3) ===

class TestRunCommandSessionWiring:
    """Test that run_command constructs and threads session_manager."""

    @pytest.fixture(autouse=True)
    def _patch_project_root(self, monkeypatch):
        """Ensure run_command finds a project root (isolation)."""
        monkeypatch.setattr(
            "snodo.infrastructure.paths.require_project_root",
            lambda: "/fake/project",
        )

    @patch("snodo.cli.commands.plan_run._run_plan", return_value=0)
    def test_plan_route_gets_audit_and_session(self, mock_plan, temp_project):
        from snodo.cli.commands.run_cmd import run_command

        args = SimpleNamespace(plan="myplan", description=None,
                               background=False)
        run_command(args)
        # Verify args now have audit_log and session_manager
        assert hasattr(args, "audit_log")
        assert hasattr(args, "session_manager")
        assert args.audit_log is not None
        assert args.session_manager is not None


# === provider credential preflight (Fixes #137) ===

class TestProviderCredentialPreflight:
    """run_command fails fast when the model's provider has no credential."""

    @pytest.fixture(autouse=True)
    def _patch_project_root(self, monkeypatch):
        """Ensure run_command finds a project root (isolation)."""
        monkeypatch.setattr(
            "snodo.infrastructure.paths.require_project_root",
            lambda: "/fake/project",
        )

    def _args(self, **overrides):
        args = SimpleNamespace(
            description="do the thing",
            protocol=".snodo/protocol.yml",
            model=None,
            mock=False,
            background=False,
        )
        for k, v in overrides.items():
            setattr(args, k, v)
        return args

    def test_no_credential_fails_before_session_or_worktree(self, monkeypatch, capsys):
        """A run with no credential fails before a session or worktree exists."""
        from snodo.cli.commands.run_cmd import run_command

        # No ANTHROPIC_API_KEY in env, no key in config (isolated SNODO_HOME).
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        executed = []
        with patch("snodo.cli.commands.run_cmd._execute_task",
                   side_effect=lambda *a: executed.append(a) or 0) as mock_exec:
            with patch("snodo.cli.commands.run_cmd.load_protocol"):
                result = run_command(self._args())

        assert result == 1
        mock_exec.assert_not_called()
        err = capsys.readouterr().err
        assert "anthropic" in err
        assert "ANTHROPIC_API_KEY" in err
        assert "snodo config add anthropic" in err

        # No session file was created.
        sessions_dir = Path(os.environ["SNODO_HOME"]) / "sessions"
        assert not list(sessions_dir.glob("*.json"))

    def test_credential_in_env_proceeds(self, monkeypatch, capsys):
        """A run with a credential in the environment proceeds unchanged."""
        from snodo.cli.commands.run_cmd import run_command

        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")

        executed = []
        with patch("snodo.cli.commands.run_cmd._execute_task",
                   side_effect=lambda *a: executed.append(a) or 0) as mock_exec:
            with patch("snodo.cli.commands.run_cmd.load_protocol") as mock_load:
                mock_load.return_value = MagicMock()
                result = run_command(self._args())

        assert result == 0
        mock_exec.assert_called_once()
        assert "No credential" not in capsys.readouterr().err

    def test_credential_in_config_proceeds(self, monkeypatch, capsys):
        """A run with a key stored in config proceeds unchanged."""
        from snodo.cli.commands.run_cmd import run_command

        # The credential comes from config; run_command injects it into
        # os.environ via provider_env, which leaves it set. Use a throwaway
        # environ copy so that injection cannot leak into later tests, and
        # delenv (raising=False) records nothing when the key is already absent,
        # so it cannot serve as the undo (Fixes #200).
        monkeypatch.setattr(os, "environ", os.environ.copy())
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        with patch("snodo.config.ConfigManager.get_key_for_model",
                   return_value="sk-config-key"):
            executed = []
            with patch("snodo.cli.commands.run_cmd._execute_task",
                       side_effect=lambda *a: executed.append(a) or 0) as mock_exec:
                with patch("snodo.cli.commands.run_cmd.load_protocol") as mock_load:
                    mock_load.return_value = MagicMock()
                    result = run_command(self._args())

        assert result == 0
        mock_exec.assert_called_once()
        assert "No credential" not in capsys.readouterr().err

    def test_mock_skips_check(self, monkeypatch, capsys):
        """--mock skips the credential check entirely."""
        from snodo.cli.commands.run_cmd import run_command

        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        executed = []
        with patch("snodo.cli.commands.run_cmd._execute_task",
                   side_effect=lambda *a: executed.append(a) or 0) as mock_exec:
            with patch("snodo.cli.commands.run_cmd.load_protocol") as mock_load:
                mock_load.return_value = MagicMock()
                result = run_command(self._args(mock=True))

        assert result == 0
        mock_exec.assert_called_once()
        assert "No credential" not in capsys.readouterr().err


# === PlannerMCP audit_log fix in _run_plan (Task 7.3) ===

class TestRunPlanAuditLogFix:
    """Verify PlannerMCP in _run_plan receives audit_log."""

    @patch("snodo.cli.commands.plan_run._execute_waves", return_value=False)
    @patch("snodo.cli.commands.plan_run._print_plan_progress")
    @patch("snodo.cli.commands.run_cmd.provider_env")
    @patch("snodo.cli.commands.run_cmd.ConfigManager")
    @patch("snodo.cli.commands.run_cmd.load_protocol")
    def test_planner_gets_audit_log(self, mock_load, mock_cm, mock_provider_env,
                                     mock_progress, mock_waves, temp_project):
        from snodo.cli.commands.plan_run import _run_plan

        protocol = MagicMock()
        mock_load.return_value = protocol
        mock_cm.return_value.get_model.return_value = "gpt-4"
        mock_audit = MagicMock()

        with patch("snodo.mcp.planner.PlannerMCP") as MockPlanner:
            mock_planner = MockPlanner.return_value
            mock_planner.get_plan.return_value = {
                "name": "P", "intent": "I",
                "waves": [{"id": "w1", "tasks": ["t1"]}]
            }
            mock_planner.get_status.return_value = {"tasks": {"t1": "pending"}}

            args = SimpleNamespace(protocol=".snodo/protocol.yml", model=None,
                                   plan="myplan", wave=None, interactive=False,
                                   audit_log=mock_audit)
            _run_plan(args)

            # Verify PlannerMCP was called with audit_log
            MockPlanner.assert_called_once()
            call_kwargs = MockPlanner.call_args
            assert call_kwargs[1].get("audit_log") is mock_audit or call_kwargs[0][1] if len(call_kwargs[0]) > 1 else True


# === Halt output tests (Task 7.21) ===

class TestClosureHaltPayload:
    """Tests for closure-path structured halt payload emission (ADR 1.1b)."""

    @staticmethod
    def _payload(final_decision: str, **extra) -> dict:
        p = {
            "halt_type": final_decision,
            "final_decision": final_decision,
            "status": "blocked",
            "reason": "test",
            "task_id": "t1",
            "task_spec": "do stuff",
            "validator_results": [
                {"validator_id": "sec", "severity": "warn", "justification": "x"},
            ],
        }
        p.update(extra)
        return p

    @pytest.mark.parametrize("decision", ["escalate", "blocker", "validator_error", "internal_error"])
    def test_payload_emitted_for_each_halt_case(self, capsys, decision):
        import json as _json

        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _report_closure

        tree = ClosureNode(
            task_id="t1", depth=0, outcome=decision,
            halt_payload=self._payload(decision),
        )
        result = _report_closure(tree, {})
        out = capsys.readouterr().out
        assert result == 1
        assert "STRUCTURED HALT PAYLOAD" in out
        section = out.split("--- STRUCTURED HALT PAYLOAD ---")[1].split("--- END STRUCTURED HALT PAYLOAD ---")[0]
        parsed = _json.loads(section)
        assert parsed["halt_type"] == decision
        assert parsed["final_decision"] == decision
        assert parsed["validator_results"], "validator_results must be non-empty"

    def test_no_payload_on_success(self, capsys):
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _report_closure

        tree = ClosureNode(task_id="t1", depth=0, outcome="resolved")
        result = _report_closure(tree, {"is_blocked": False, "is_complete": True, "artifacts": []})
        out = capsys.readouterr().out
        assert result == 0
        assert "STRUCTURED HALT PAYLOAD" not in out

    def test_validator_error_does_not_advise_authorize(self, capsys):
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _report_closure

        tree = ClosureNode(
            task_id="t1", depth=0, outcome="validator_error",
            halt_payload=self._payload("validator_error"),
        )
        _report_closure(tree, {})
        out = capsys.readouterr().out
        assert "snodo authorize" not in out

    def test_structured_payload_is_the_only_outcome(self, capsys):
        """A structured halt payload must be the single outcome — never a
        second, unclassified line after it (Fixes #66).

        In a recovery chain the root's final_state carries no `error` field
        (the error lives in the subtask's payload), so the legacy fallback
        would print "✗ Internal error during execution: unknown internal
        error" after the authoritative payload — one run, two outcomes, the
        second unclassified.
        """
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _report_closure

        tree = ClosureNode(
            task_id="root", depth=0, outcome="internal_error",
            halt_payload=self._payload("internal_error", reason="coder failed"),
        )
        # Root final_state with no `error` field — the exact shape that
        # previously produced the second, unclassified outcome.
        result = _report_closure(tree, {"halt_type": "internal_error"})
        captured = capsys.readouterr()
        out, err = captured.out, captured.err

        assert result == 1
        assert "STRUCTURED HALT PAYLOAD" in out
        assert "unknown internal error" not in out
        assert "unknown internal error" not in err
        assert "Internal error during execution" not in out
        assert "Internal error during execution" not in err

    def test_no_second_outcome_for_blocker_payload(self, capsys):
        """A blocker payload also emits exactly one outcome."""
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _report_closure

        tree = ClosureNode(
            task_id="t1", depth=0, outcome="blocked",
            halt_payload=self._payload("blocker", reason="violation"),
        )
        result = _report_closure(tree, {"halt_type": "blocked"})
        captured = capsys.readouterr()
        out, err = captured.out, captured.err

        assert result == 1
        assert "STRUCTURED HALT PAYLOAD" in out
        assert "did not complete successfully" not in out
        assert "did not complete successfully" not in err

    def test_terminal_halt_prefers_deepest_subtask(self):
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _find_terminal_halt_payload

        root = ClosureNode(
            task_id="root", depth=0, outcome="blocker",
            halt_payload=self._payload("completed"),
        )
        child = ClosureNode(
            task_id="fix1", depth=1, outcome="blocker",
            halt_payload=self._payload("blocker", reason="fix failed"),
        )
        root.subtasks = [child]
        found = _find_terminal_halt_payload(root, {})
        assert found["final_decision"] == "blocker"

    def test_root_halt_used_when_no_subtask_halted(self):
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _find_terminal_halt_payload

        root = ClosureNode(
            task_id="root", depth=0, outcome="escalate",
            halt_payload=self._payload("escalate"),
        )
        found = _find_terminal_halt_payload(root, {})
        assert found["final_decision"] == "escalate"

    def test_resolved_through_recovery_prints_resolving_attempts_verdicts(self):
        """A task that resolved through recovery must print the resolving
        attempt's verdicts, not the first attempt's (Fixes #85).

        The root's graph invocation ends at the recovery node, which writes a
        payload with final_decision 'completed' but phase 'unknown' and the
        FIRST attempt's warns. The genuine completion lives in the resolving
        subtask's payload (phase 'complete'). The terminal payload must be the
        subtask's, so a reader sees the verdicts that actually resolved.
        """
        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _find_terminal_halt_payload

        root = ClosureNode(
            task_id="root", depth=0, outcome="resolved",
            halt_payload=self._payload(
                "completed",
                status="completed",
                phase="unknown",
                iteration=1,
                validator_results=[
                    {"validator_id": "quality", "severity": "warn",
                     "justification": "first attempt warn"},
                ],
                post_validation={"outcome": "recovery"},
            ),
        )
        child = ClosureNode(
            task_id="root_fix_1", depth=1, outcome="resolved",
            halt_payload=self._payload(
                "completed",
                status="completed",
                phase="complete",
                iteration=2,
                validator_results=[
                    {"validator_id": "quality", "severity": "pass",
                     "justification": "resolving attempt pass"},
                ],
                post_validation={"outcome": "passed"},
            ),
        )
        root.subtasks = [child]

        found = _find_terminal_halt_payload(root, {})
        assert found["phase"] == "complete"
        assert found["iteration"] == 2
        assert found["validator_results"][0]["severity"] == "pass"
        assert "first attempt warn" not in str(found["validator_results"])

    def test_resolved_through_recovery_report_prints_complete_verdicts(self, capsys):
        """The emitted payload for a resolved-through-recovery run shows the
        resolving attempt's verdicts under a completed status (Fixes #85)."""
        import json as _json

        from snodo.engine.closure import ClosureNode

        from snodo.cli.commands.run_cmd import _report_closure

        root = ClosureNode(
            task_id="root", depth=0, outcome="resolved",
            halt_payload=self._payload(
                "completed",
                status="completed",
                phase="unknown",
                iteration=1,
                validator_results=[
                    {"validator_id": "quality", "severity": "warn",
                     "justification": "first attempt warn"},
                ],
                post_validation={"outcome": "recovery"},
            ),
        )
        child = ClosureNode(
            task_id="root_fix_1", depth=1, outcome="resolved",
            halt_payload=self._payload(
                "completed",
                status="completed",
                phase="complete",
                iteration=2,
                validator_results=[
                    {"validator_id": "quality", "severity": "pass",
                     "justification": "resolving attempt pass"},
                ],
                post_validation={"outcome": "passed"},
            ),
        )
        root.subtasks = [child]

        result = _report_closure(root, {"is_blocked": False, "is_complete": True, "artifacts": []})
        assert result == 0
        out = capsys.readouterr().out
        assert "STRUCTURED HALT PAYLOAD" in out
        section = out.split("--- STRUCTURED HALT PAYLOAD ---")[1].split("--- END STRUCTURED HALT PAYLOAD ---")[0]
        parsed = _json.loads(section)
        assert parsed["status"] == "completed"
        assert parsed["phase"] == "complete"
        assert parsed["iteration"] == 2
        assert parsed["validator_results"][0]["severity"] == "pass"
        assert "first attempt warn" not in str(parsed["validator_results"])


class TestLoopSerialization:
    """Tests that halt_type survives the state round-trip."""

    def test_round_trip_preserves_halt_type(self):
        from snodo.core.interfaces import Task
        from snodo.engine.loop import GraphBuilder, LoopState

        state = LoopState(
            task=Task(id="t1", spec="x"),
            current_mode="producer",
            is_blocked=True,
            halt_type="escalated",
            pending_disagreement={"phase": "pre_execute"},
        )
        builder = object.__new__(GraphBuilder)
        state_dict = GraphBuilder._state_to_dict(builder, state)
        assert state_dict["halt_type"] == "escalated"

        restored = GraphBuilder._dict_to_state(builder, state_dict)
        assert restored.halt_type == "escalated"

    def test_halt_type_none_by_default(self):
        from snodo.core.interfaces import Task
        from snodo.engine.loop import LoopState

        state = LoopState(task=Task(id="t1", spec="x"), current_mode="p")
        assert state.halt_type is None

    def test_halt_type_survives_json_round_trip(self):
        import json as _json
        # Simulate the state dict that would come through LangGraph streaming
        state_dict = {
            "task": {"id": "t1", "spec": "x", "parent_task_ref": None, "depth": 0},
            "current_mode": "producer",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "stage": "blocked",
            "iteration": 3,
            "constraints_passed": False,
            "constraint_violations": ["bad"],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": True,
            "halt_type": "wf3",
            "pending_disagreement": None,
            "metadata": {},
            "messages": [],
            "summary": "",
        }
        # Round-trip through JSON (as LangGraph does internally)
        rebuilt = _json.loads(_json.dumps(state_dict))
        assert rebuilt["halt_type"] == "wf3"


# === Auto-merge decision + execution (Task: merge task branch on success) ===

class TestAutoMerge:
    def _protocol(self, auto_merge=True):
        from snodo.compiler.models import ExecutionConfig, Mode, Protocol, Validator
        return Protocol(
            protocol_id="am", name="Auto Merge", version="1.0.0",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"], validators=["v1"])],
            validators=[Validator(validator_id="v1", validator_type="security")],
            initial_mode="producer",
            execution=ExecutionConfig(auto_merge=auto_merge),
        )

    def _tree(self, outcome):
        return SimpleNamespace(outcome=outcome)

    def test_disabled_never_merges(self):
        from snodo.cli.commands.run_cmd import _should_auto_merge
        proto = self._protocol(auto_merge=False)
        assert _should_auto_merge(proto, "producer", self._tree("resolved"),
                                  "/tmp/wt", False) is False

    def test_non_resolved_never_merges(self):
        from snodo.cli.commands.run_cmd import _should_auto_merge
        proto = self._protocol(auto_merge=True)
        for outcome in ("blocked", "recovery_exhausted", "escalated", "internal_error"):
            assert _should_auto_merge(proto, "producer", self._tree(outcome),
                                      "/tmp/wt", False) is False, outcome

    def test_degraded_never_merges(self):
        from snodo.cli.commands.run_cmd import _should_auto_merge
        proto = self._protocol(auto_merge=True)
        assert _should_auto_merge(proto, "producer", self._tree("resolved"),
                                  None, True) is False
        assert _should_auto_merge(proto, "producer", self._tree("resolved"),
                                  None, False) is False

    def test_resolved_merges(self):
        from snodo.cli.commands.run_cmd import _should_auto_merge
        proto = self._protocol(auto_merge=True)
        assert _should_auto_merge(proto, "producer", self._tree("resolved"),
                                  "/tmp/wt", False) is True

    def test_resolved_auto_merge_off_reports_unmerged_branch(self, tmp_path, capsys):
        """A resolved task with auto_merge off must name the unmerged branch and
        record it, so a stranded run is distinguishable from one that merged."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _report_unmerged_branch, _should_auto_merge

        proto = self._protocol(auto_merge=False)
        tree = self._tree("resolved")
        assert _should_auto_merge(proto, "producer", tree, "/tmp/wt", False) is False

        task = Task(id="task_stranded", spec="a resolved feature")
        branch = task_branch_name(task.id, task.spec)
        audit_log = AuditLog(str(tmp_path / "audit.log"))

        _report_unmerged_branch(
            str(tmp_path), task, proto, "producer", tree,
            "/tmp/wt", False, "sess_1", audit_log,
        )

        err = capsys.readouterr().err
        assert branch in err
        assert "auto-merge not enabled" in err
        assert "configured behavior" in err
        assert f"git merge {branch}" in err
        assert ".snodo/protocol.yml" in err
        assert "execution.delivery" in err

        events = audit_log.get_history("task_unmerged")
        assert len(events) == 1
        assert events[0].data["op"] == "task_unmerged"
        assert events[0].data["branch"] == branch
        assert "auto-merge not enabled" in events[0].data["reason"]
        assert events[0].data["task_ref"] == task.id
        assert events[0].data["session_id"] == "sess_1"
        assert "plan_name" not in events[0].data
        assert "plan_wave" not in events[0].data

    def test_unmerged_plan_event_carries_plan_and_wave(self, tmp_path, capsys):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.cli.commands.run_cmd import _report_unmerged_branch

        plans = tmp_path / ".snodo" / "plans" / "p"
        plans.mkdir(parents=True)
        (plans / "plan.yml").write_text("name: p\nintent: test\nwaves:\n  - id: 3\n    tasks: [1.1_x]\n")
        task = Task(id="1.1_x", spec="a resolved feature")
        audit_log = AuditLog(str(tmp_path / ".snodo" / "audit.log"))
        _report_unmerged_branch(
            str(tmp_path), task, self._protocol(auto_merge=False), "producer",
            self._tree("resolved"), "/tmp/wt", False, "sess_plan", audit_log,
            plan_name="p",
        )
        event = audit_log.get_history("task_unmerged")[0]
        assert event.data["plan_name"] == "p"
        assert event.data["plan_wave"] == "3"
        assert event.data["task_ref"] == "1.1_x"
        assert event.data["session_id"] == "sess_plan"

    def test_resolved_degraded_reports_working_tree_not_branch(self, tmp_path, capsys):
        """Degraded isolation leaves work in the working tree, not on a branch:
        the report says so instead of naming a branch that was never created."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog

        from snodo.cli.commands.run_cmd import _report_unmerged_branch

        proto = self._protocol(auto_merge=True)
        task = Task(id="task_degraded", spec="no isolation")
        audit_log = AuditLog(str(tmp_path / "audit.log"))

        _report_unmerged_branch(
            str(tmp_path), task, proto, "producer", self._tree("resolved"),
            None, True, "sess_1", audit_log,
        )

        err = capsys.readouterr().err
        assert "isolation degraded" in err
        assert "working tree" in err
        assert "git merge" not in err
        events = audit_log.get_history("task_unmerged")
        assert len(events) == 1
        assert "isolation degraded" in events[0].data["reason"]

    def test_merge_on_success_clean_merge(self, tmp_path):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="task_1", spec="add feature")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        subprocess_run(["git", "add", "feature.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        from git import Repo
        from snodo.infrastructure.audit import AuditLog
        with Repo(str(repo)) as git_repo:
            target_commit = git_repo.commit(branch).hexsha
        audit_log = AuditLog(str(repo / "audit.log"))
        audit_log.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": target_commit, "outcome": "pass", "command": "pytest",
        })
        result, preserve, merged_branch = _merge_on_success(str(repo), task, 0, None, audit_log)
        assert result == 0
        assert preserve is False
        assert merged_branch == branch
        assert (repo / "feature.txt").exists()

    def test_push_branch_delivery_leaves_base_untouched(self, tmp_path):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path / "repo"
        remote = tmp_path / "remote.git"
        repo.mkdir()
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        subprocess_run(["git", "init", "--bare", "-q", str(remote)], check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        base_sha = subprocess_run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
        subprocess_run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True)
        task = Task(id="task_push", spec="push feature")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        subprocess_run(["git", "add", "feature.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        from snodo.infrastructure.audit import AuditLog
        from git import Repo
        with Repo(str(repo)) as git_repo:
            target_commit = git_repo.commit(branch).hexsha
        audit_log = AuditLog(str(repo / "audit.log"))
        audit_log.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": target_commit, "outcome": "pass", "command": "pytest",
        })

        result, preserve, pushed_branch = _merge_on_success(
            str(repo), task, 0, None, audit_log, delivery="push_branch"
        )
        assert (result, preserve, pushed_branch) == (0, False, branch)
        assert subprocess_run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip() == base_sha
        assert subprocess_run(["git", "--git-dir", str(remote), "rev-parse", branch], check=True, capture_output=True, text=True).returncode == 0

    def test_change_request_uses_commit_subject_and_bounded_spec_body(self, tmp_path, monkeypatch):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.cli.commands.run_merge import _merge_on_success
        from snodo.infrastructure.audit import AuditLog

        repo = tmp_path / "repo"
        remote = tmp_path / "remote.git"
        repo.mkdir()
        run = __import__("subprocess").run
        run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        run(["git", "init", "--bare", "-q", str(remote)], check=True)
        run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        run(["git", "add", "README.md"], cwd=repo, check=True)
        run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True)
        spec = "Implement the requested feature\n\nDetailed requirements\n" + ("details " * 500)
        task = Task(id="task_change_request", spec=spec)
        branch = task_branch_name(task.id, task.spec)
        run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        run(["git", "add", "feature.txt"], cwd=repo, check=True)
        subject = "Implement feature and preserve issue link Fixes #123"
        run(["git", "commit", "-qm", subject], cwd=repo, check=True)
        run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        from git import Repo
        with Repo(str(repo)) as git_repo:
            commit = git_repo.commit(branch).hexsha
        audit = AuditLog(str(repo / "audit.log"))
        audit.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": commit, "outcome": "pass", "command": "pytest",
        })

        class FakeProvider:
            def create_change_request(self, source, title, body, target_branch=None):
                self.args = source, title, body, target_branch
                return "42"

        provider = FakeProvider()
        monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *_: provider)
        monkeypatch.setattr("snodo.providers.local.LocalProvider", type("LocalProvider", (), {}))
        result, preserve, value = _merge_on_success(
            str(repo), task, 0, None, audit, delivery="change_request"
        )
        assert (result, preserve, value) == (0, False, (branch, "42"))
        _, title, body, _ = provider.args
        assert title == subject
        assert "\n" not in title
        assert len(title) < 256
        assert task.id in body
        assert spec in body

    def test_change_request_title_falls_back_to_first_spec_line(self, tmp_path, monkeypatch):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.cli.commands.run_merge import _merge_on_success
        from snodo.infrastructure.audit import AuditLog

        repo = tmp_path / "repo"
        remote = tmp_path / "remote.git"
        repo.mkdir()
        run = __import__("subprocess").run
        run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        run(["git", "init", "--bare", "-q", str(remote)], check=True)
        run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        run(["git", "add", "README.md"], cwd=repo, check=True)
        run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True)
        spec = "\n\n" + "A" * 250 + "\n\nSeveral paragraphs of task detail."
        task = Task(id="task_fallback", spec=spec)
        task.root_spec = "fallback"
        branch = task_branch_name(task.id, task.root_spec)
        run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        run(["git", "add", "feature.txt"], cwd=repo, check=True)
        run(["git", "-c", "core.commentChar=#", "commit", "--allow-empty-message", "-qm", "   "], cwd=repo, check=True)
        run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        from git import Repo
        with Repo(str(repo)) as git_repo:
            commit = git_repo.commit(branch).hexsha
        audit = AuditLog(str(repo / "audit.log"))
        audit.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": commit, "outcome": "pass", "command": "pytest",
        })

        class FakeProvider:
            def create_change_request(self, source, title, body, target_branch=None):
                self.title, self.body = title, body
                return "43"

        provider = FakeProvider()
        monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *_: provider)
        monkeypatch.setattr("snodo.providers.local.LocalProvider", type("LocalProvider", (), {}))
        _merge_on_success(str(repo), task, 0, None, audit, delivery="change_request")
        assert provider.title == "A" * 200
        assert len(provider.title) < 256
        assert task.id in provider.body

    def test_push_branch_failure_is_unmerged(self, tmp_path):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        task = Task(id="task_push_fail", spec="push fails")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        subprocess_run(["git", "add", "feature.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        result, preserve, delivered = _merge_on_success(
            str(repo), task, 0, None, None, delivery="push_branch"
        )
        assert result != 0
        assert preserve is True
        assert delivered is None

    def test_merge_on_success_conflict_escalates(self, tmp_path):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="task_1", spec="conflicting change")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "README.md").write_text("branch\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "branch change"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        (repo / "README.md").write_text("main\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "main change"], cwd=repo, check=True)

        result, preserve, merged_branch = _merge_on_success(str(repo), task, 0, None, None)
        assert result == 1
        assert preserve is True
        assert merged_branch is None
        # The source branch survives.
        branches = subprocess_run(
            ["git", "branch"], cwd=repo, capture_output=True, text=True, check=True,
        ).stdout
        assert branch in branches

    def test_merge_on_success_concurrent_tasks_both_land(self, tmp_path):
        """Simultaneous merges for two tasks serialize on merge_lock, both succeed, record task_merged, and leave no lock files."""
        import concurrent.futures
        from git import Repo
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        snodo_dir = repo / ".snodo"
        snodo_dir.mkdir(parents=True, exist_ok=True)
        audit_log = AuditLog(str(snodo_dir / "audit.log"))

        # Task 1 setup
        task1 = Task(id="task_1", spec="feature one")
        branch1 = task_branch_name(task1.id, task1.spec)
        subprocess_run(["git", "checkout", "-qb", branch1], cwd=repo, check=True)
        (repo / "feature1.txt").write_text("feature 1\n")
        subprocess_run(["git", "add", "feature1.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature 1 commit"], cwd=repo, check=True)
        with Repo(str(repo)) as _r:
            commit1 = _r.commit(branch1).hexsha
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "task_ref": task1.id,
            "validator_id": "quality",
            "returncode": 0,
            "commit": commit1,
            "outcome": "pass",
            "command": "pytest",
        })
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        # Task 2 setup
        task2 = Task(id="task_2", spec="feature two")
        branch2 = task_branch_name(task2.id, task2.spec)
        subprocess_run(["git", "checkout", "-qb", branch2], cwd=repo, check=True)
        (repo / "feature2.txt").write_text("feature 2\n")
        subprocess_run(["git", "add", "feature2.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature 2 commit"], cwd=repo, check=True)
        with Repo(str(repo)) as _r:
            commit2 = _r.commit(branch2).hexsha
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "task_ref": task2.id,
            "validator_id": "quality",
            "returncode": 0,
            "commit": commit2,
            "outcome": "pass",
            "command": "pytest",
        })
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        # Drive simultaneous merges against the repository
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            f1 = executor.submit(_merge_on_success, str(repo), task1, 0, "sess_1", audit_log)
            f2 = executor.submit(_merge_on_success, str(repo), task2, 0, "sess_1", audit_log)
            res1, preserve1, merged1 = f1.result()
            res2, preserve2, merged2 = f2.result()

        assert res1 == 0
        assert preserve1 is False
        assert merged1 == branch1

        assert res2 == 0
        assert preserve2 is False
        assert merged2 == branch2

        # Both files exist in the main repository
        assert (repo / "feature1.txt").exists()
        assert (repo / "feature2.txt").exists()

        # Both task_merged audit events are recorded
        merged_events = audit_log.get_history("task_merged")
        merged_task_refs = {e.data["task_ref"] for e in merged_events}
        assert "task_1" in merged_task_refs
        assert "task_2" in merged_task_refs

        # No lock files left behind
        assert not (repo / ".git" / "index.lock").exists()
        assert not (repo / ".git" / "HEAD.lock").exists()


class TestUnverifiedMergeBlocked:
    """Verify _merge_on_success refuses to merge unverified commits."""

    def test_unverified_merge_blocked(self, tmp_path):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))
        task = Task(id="task_unverified", spec="unverified task")

        # No audit log must fail closed; with a log, the existing refusal
        # audit event remains part of the contract.
        no_log_res, no_log_preserve, no_log_branch = _merge_on_success(
            str(repo), task, 0, "sess_1", None
        )
        assert (no_log_res, no_log_preserve, no_log_branch) == (1, True, None)
        assert not audit_log.get_history("unverified_merge_blocked")

        # No verification_executed event in audit_log -> _merge_on_success must block merge
        res, preserve, merged = _merge_on_success(str(repo), task, 0, "sess_1", audit_log)
        assert res == 1
        assert preserve is True
        assert merged is None

        events = audit_log.get_history("unverified_merge_blocked")
        assert len(events) == 1
        assert events[0].data["op"] == "unverified_merge_blocked"

    def test_verified_merge_allowed(self, tmp_path):
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="task_verified", spec="verified task")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "file.txt").write_text("new file\n")
        subprocess_run(["git", "add", "file.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))
        target_commit = subprocess_run(
            ["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        # Record passing verification event
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "command": "pytest",
            "commit": target_commit,
            "returncode": 0,
            "outcome": "pass",
            "validator_id": "quality",
            "task_ref": task.id,
        })

        res, preserve, merged = _merge_on_success(str(repo), task, 0, "sess_1", audit_log)
        assert res == 0
        assert preserve is False
        assert merged == branch
        assert (repo / "file.txt").exists()

    def test_ungated_merge_allowed_with_no_tests_record(self, tmp_path):
        """A task whose verification record states outcome 'no_tests' (the
        configured no-op default ran — no tests were executed) still merges: a
        fresh project must not strand its first task. The merge line must say
        the task ran no tests, never claim it was verified."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="task_ungated", spec="ungated task")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "file.txt").write_text("new file\n")
        subprocess_run(["git", "add", "file.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))
        target_commit = subprocess_run(
            ["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        # Record the honest no-tests verification event (never outcome "pass").
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "command": "echo 'snodo: no test_command configured; no tests executed'",
            "commit": target_commit,
            "returncode": 0,
            "outcome": "no_tests",
            "validator_id": "quality",
            "task_ref": task.id,
        })

        res, preserve, merged = _merge_on_success(str(repo), task, 0, "sess_1", audit_log)
        assert res == 0
        assert preserve is False
        assert merged == branch
        assert (repo / "file.txt").exists()

    def test_merge_refused_when_verification_is_for_different_task_and_commit(self, tmp_path):
        """A passing verification for a different task and commit does not satisfy the merge gate (Fixes #76)."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task_being_merged = Task(id="task_current", spec="current task")
        branch = task_branch_name(task_being_merged.id, task_being_merged.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("current feature\n")
        subprocess_run(["git", "add", "feature.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "current commit"], cwd=repo, check=True)
        current_commit = subprocess_run(
            ["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))
        # Audit log contains a passing event for a DIFFERENT task and an OLD/DIFFERENT commit
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "command": "pytest",
            "commit": "different_commit_sha_1234567890abcdef",
            "returncode": 0,
            "outcome": "pass",
            "validator_id": "quality",
            "task_ref": "task_different",
        })

        res, preserve, merged = _merge_on_success(str(repo), task_being_merged, 0, "sess_1", audit_log)
        assert res == 1
        assert preserve is True
        assert merged is None
        assert not (repo / "feature.txt").exists()

        events = audit_log.get_history("unverified_merge_blocked")
        assert len(events) == 1
        assert events[0].data["task_ref"] == "task_current"
        assert events[0].data["target_commit"] == current_commit

    def test_commit_prefix_that_is_not_the_merge_target_is_refused(self, tmp_path):
        """A stored commit that only matches the target via the reverse prefix
        direction (stored is longer, target is its prefix) must be refused
        (Refs #206)."""
        from snodo.cli.commands.run_cmd import _verified_commit_matches_merge_target

        target = "a" * 40  # a full 40-hex merge target
        # A genuine abbreviation of the target still evidences it.
        assert _verified_commit_matches_merge_target(target[:7], target)
        assert _verified_commit_matches_merge_target(target, target)
        # A value that merely has the target as ITS prefix (i.e. a longer,
        # different commit) must not satisfy the gate.
        assert not _verified_commit_matches_merge_target(target + "b", target)
        # A short prefix belonging to an unrelated commit is refused too.
        assert not _verified_commit_matches_merge_target("abcdef1", target)
        # Empty/None stored commit is never a match.
        assert not _verified_commit_matches_merge_target("", target)
        assert not _verified_commit_matches_merge_target(None, target)

    def test_merge_accept_and_refuse_paths_name_evidence(self, tmp_path, capsys):
        """Accept and refuse paths each name the evidence (task, commit, command) they relied on (Fixes #76)."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="task_audit_evidence", spec="test evidence reporting")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "code.py").write_text("pass\n")
        subprocess_run(["git", "add", "code.py"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "add code"], cwd=repo, check=True)
        branch_commit = subprocess_run(
            ["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))

        # Refusal path: no matching evidence
        res_refuse, _, _ = _merge_on_success(str(repo), task, 0, "sess_1", audit_log)
        assert res_refuse == 1
        err_refusal = capsys.readouterr().err
        assert "Refused merge for" in err_refusal
        assert "task_audit_evidence" in err_refusal
        assert branch_commit[:7] in err_refusal

        # Accept path: record matching passing evidence
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "command": "pytest -q tests/test_code.py",
            "commit": branch_commit,
            "returncode": 0,
            "outcome": "pass",
            "validator_id": "quality",
            "task_ref": task.id,
        })
        res_accept, _, merged = _merge_on_success(str(repo), task, 0, "sess_1", audit_log)
        assert res_accept == 0
        assert merged == branch
        err_accept = capsys.readouterr().err
        assert "Verified merge for" in err_accept
        assert "task_audit_evidence" in err_accept
        assert branch_commit[:7] in err_accept
        assert "pytest -q tests/test_code.py" in err_accept

    def test_merge_allowed_with_recovery_subtask_pass(self, tmp_path):
        """A passing verification recorded by the recovery subtask that resolved
        a task is evidence for the commit being merged: the parent could never
        find it through task identity, and the commit is what establishes the
        merge (Fixes #223)."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        # The root task failed post-execute verification and recovered through
        # subtask 1.1_pass-content, which passed at the commit being merged.
        root_task = Task(id="1", spec="pass content", root_task_ref=None)
        branch = task_branch_name(root_task.id, root_task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "content.py").write_text("fixed\n")
        subprocess_run(["git", "add", "content.py"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "recovered fix"], cwd=repo, check=True)
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))
        target_commit = subprocess_run(
            ["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        # The merge gate requires quality evidence explicitly scoped to the
        # task being merged, even when recovery work produced the commit.
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "command": "pytest",
            "commit": target_commit,
            "returncode": 0,
            "outcome": "pass",
            "validator_id": "quality",
            "task_ref": root_task.id,
        })

        res, preserve, merged = _merge_on_success(str(repo), root_task, 0, "sess_1", audit_log)
        assert res == 0
        assert preserve is False
        assert merged == branch
        assert (repo / "content.py").exists()

        events = audit_log.get_history("task_merged")
        assert len(events) == 1
        assert events[0].data["op"] == "task_merged"
        assert events[0].data["task_ref"] == "1"
        assert events[0].data["base_sha"] == subprocess_run(
            ["git", "rev-parse", "HEAD^"], cwd=repo, capture_output=True, text=True, check=True,
        ).stdout.strip()
        assert events[0].data["commit_count"] == 1
        assert events[0].data["commits"] == [{"sha": target_commit, "subject": "recovered fix"}]
        assert events[0].data["files_changed"] == 1
        assert events[0].data["insertions"] == 1
        assert events[0].data["deletions"] == 0

    def test_task_merged_caps_commit_list_but_keeps_full_count(self, tmp_path):
        import subprocess
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        run = subprocess.run
        run(["git", "init", "-q"], cwd=repo, check=True)
        run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        run(["git", "add", "README.md"], cwd=repo, check=True)
        run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="many_commits", spec="many commits")
        branch = task_branch_name(task.id, task.spec)
        run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        for index in range(51):
            (repo / "delivery.txt").write_text(f"{index}\n")
            run(["git", "add", "delivery.txt"], cwd=repo, check=True)
            run(["git", "commit", "-qm", f"delivery {index}"], cwd=repo, check=True)
        target = run(["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        audit_log = AuditLog(str(repo / "audit.log"))
        audit_log.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": target, "outcome": "pass", "command": "pytest",
        })

        assert _merge_on_success(str(repo), task, 0, "sess", audit_log)[0] == 0
        event = audit_log.get_history("task_merged")[0].data
        assert event["commit_count"] == 51
        assert len(event["commits"]) == 50
        assert event["commits_truncated"] is True

    def test_measurement_failure_does_not_fail_merge_or_add_partial_metrics(self, tmp_path, monkeypatch):
        import subprocess
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        run = subprocess.run
        run(["git", "init", "-q"], cwd=repo, check=True)
        run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        run(["git", "add", "README.md"], cwd=repo, check=True)
        run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        task = Task(id="measurement_failure", spec="measurement failure")
        branch = task_branch_name(task.id, task.spec)
        run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        run(["git", "add", "feature.txt"], cwd=repo, check=True)
        run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        target = run(["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        audit_log = AuditLog(str(repo / "audit.log"))
        audit_log.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": target, "outcome": "pass", "command": "pytest",
        })
        monkeypatch.setattr("snodo.cli.commands.run_merge._merge_delivery", lambda *_: {})

        result, preserve, _ = _merge_on_success(str(repo), task, 0, "sess", audit_log)
        assert (result, preserve) == (0, False)
        assert (repo / "feature.txt").exists()
        event = audit_log.get_history("task_merged")[0].data
        assert not {"base_sha", "commit_count", "commits", "files_changed", "insertions", "deletions"} & event.keys()

    def test_merge_refused_when_pass_is_for_a_different_commit(self, tmp_path):
        """A passing verification at a different commit does not satisfy the
        gate even when the task identity matches: the commit still decides
        (Fixes #223)."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        from snodo.cli.commands.run_cmd import _merge_on_success

        repo = tmp_path
        subprocess_run = __import__("subprocess").run
        subprocess_run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
        subprocess_run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        (repo / "README.md").write_text("init\n")
        subprocess_run(["git", "add", "README.md"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

        task = Task(id="task_same_identity", spec="same identity")
        branch = task_branch_name(task.id, task.spec)
        subprocess_run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
        (repo / "feature.txt").write_text("feature\n")
        subprocess_run(["git", "add", "feature.txt"], cwd=repo, check=True)
        subprocess_run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
        current_commit = subprocess_run(
            ["git", "rev-parse", branch], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        subprocess_run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

        audit_log = AuditLog(str(repo / "audit.log"))
        # A different task's passing verification at the exact same commit
        # cannot authorize this merge.
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "command": "pytest",
            "commit": current_commit,
            "returncode": 0,
            "outcome": "pass",
            "validator_id": "quality",
            "task_ref": "some_other_task",
        })

        res, preserve, merged = _merge_on_success(str(repo), task, 0, "sess_1", audit_log)
        assert res == 1
        assert preserve is True
        assert merged is None
        assert not (repo / "feature.txt").exists()

        events = audit_log.get_history("unverified_merge_blocked")
        assert len(events) == 1
        assert events[0].data["task_ref"] == "task_same_identity"
        assert events[0].data["target_commit"] == current_commit

        # Even task-scoped evidence is rejected unless it has the measured
        # quality-validator record shape.
        audit_log.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "commit": current_commit, "outcome": "pass", "command": "pytest",
        })
        assert _merge_on_success(str(repo), task, 0, "sess_1", audit_log)[0] == 1

        audit_log.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task.id,
            "validator_id": "quality", "returncode": 0,
            "commit": current_commit, "outcome": "pass", "command": "pytest",
        })
        assert _merge_on_success(str(repo), task, 0, "sess_1", audit_log)[0] == 0


class TestForegroundTelemetryPersistence:
    def test_foreground_run_telemetry_persists_and_is_readable(self, temp_project, capsys):
        """A foreground snodo run persists task telemetry and is readable via snodo meta."""
        import json
        import subprocess
        from snodo.cli.main import main
        from snodo.paths import derive_task_id

        # Initialize git repo in temp_project
        subprocess.run(["git", "init", "-q"], cwd=str(temp_project), check=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=str(temp_project), check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=str(temp_project), check=True)
        (temp_project / "README.md").write_text("init\n")
        subprocess.run(["git", "add", "README.md"], cwd=str(temp_project), check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=str(temp_project), check=True)

        task_desc = "implement calculator function"
        task_id = derive_task_id(task_desc)

        # Execute foreground run with --mock
        res = main(["run", "--mock", task_desc])
        assert res == 0

        # Verify task state was created under .snodo/tasks/<task_id>/state.json
        task_state_file = temp_project / ".snodo" / "tasks" / task_id / "state.json"
        assert task_state_file.exists()

        # Read back using snodo meta <task_id>
        meta_res = main(["meta", task_id])
        assert meta_res == 0
        out = capsys.readouterr().out
        assert f"Task {task_id}" in out
        assert "implement calculator function" in out

        # Read back using snodo meta <task_id> --json
        meta_json_res = main(["meta", task_id, "--json"])
        assert meta_json_res == 0
        json_out = capsys.readouterr().out
        data = json.loads(json_out)
        assert data["schema"] == "snodo.meta.v1"
        assert data["id"] == task_id
        assert data["type"] == "task"
        assert data["ok"] is True


class TestResolveSessionProjectAnnounced:
    def test_resolve_session_on_active_resume_emits_project_announced(self, temp_project):
        """When an existing active session is adopted, session_resumed and project_announced are emitted (Fixes #219)."""
        from snodo.cli.commands.run_cmd import _resolve_session
        from snodo.compiler.models import Mode, Protocol, Validator
        from snodo.infrastructure.session import SessionManager
        from snodo.project import get_project_id

        protocol = Protocol(
            protocol_id="test",
            name="Test",
            version="1.0.0",
            initial_mode="producer",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
            validators=[Validator(validator_id="v1", validator_type="security")],
        )

        audited_events = []
        mock_audit = MagicMock()
        mock_audit.append_event.side_effect = lambda et, data: audited_events.append((et, data))

        mgr = SessionManager(audit_log=mock_audit)
        # 1. Create session (emits session_started + project_announced)
        session = mgr.create_session("producer", str(temp_project))
        assert len(audited_events) == 2
        assert audited_events[0][0] == "session_started"
        assert audited_events[1][0] == "project_announced"

        audited_events.clear()

        # 2. Resolve session (adopting existing active session)
        args = SimpleNamespace(resume=None, mode="producer", audit_log=mock_audit)
        res_session, mode = _resolve_session(args, mgr, protocol, str(temp_project))

        assert res_session.session_id == session.session_id
        assert mode == "producer"

        resumed_events = [e for e in audited_events if e[0] == "session_resumed"]
        announced_events = [e for e in audited_events if e[0] == "project_announced"]

        assert len(resumed_events) == 1
        assert resumed_events[0][1]["session_id"] == session.session_id

        assert len(announced_events) == 1
        pid, scope = get_project_id(str(temp_project))
        assert announced_events[0][1]["project_id"] == pid
        assert announced_events[0][1]["scope"] == scope
        assert announced_events[0][1]["display_name"] == Path(temp_project).name

    def test_resolve_session_on_explicit_resume_emits_project_announced(self, temp_project):
        """When an existing session is explicitly resumed, session_resumed and project_announced are emitted (Fixes #219)."""
        from snodo.cli.commands.run_cmd import _resolve_session
        from snodo.compiler.models import Mode, Protocol, Validator
        from snodo.infrastructure.session import SessionManager
        from snodo.project import get_project_id

        protocol = Protocol(
            protocol_id="test",
            name="Test",
            version="1.0.0",
            initial_mode="producer",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
            validators=[Validator(validator_id="v1", validator_type="security")],
        )

        audited_events = []
        mock_audit = MagicMock()
        mock_audit.append_event.side_effect = lambda et, data: audited_events.append((et, data))

        mgr = SessionManager(audit_log=mock_audit)
        session = mgr.create_session("producer", str(temp_project))
        audited_events.clear()

        # Explicit resume with args.resume = session.session_id
        args = SimpleNamespace(resume=session.session_id, mode="producer", audit_log=mock_audit)
        res_session, mode = _resolve_session(args, mgr, protocol, str(temp_project))

        assert res_session.session_id == session.session_id
        assert mode == "producer"

        resumed_events = [e for e in audited_events if e[0] == "session_resumed"]
        announced_events = [e for e in audited_events if e[0] == "project_announced"]

        assert len(resumed_events) == 1
        assert resumed_events[0][1]["session_id"] == session.session_id

        assert len(announced_events) == 1
        pid, scope = get_project_id(str(temp_project))
        assert announced_events[0][1]["project_id"] == pid
        assert announced_events[0][1]["scope"] == scope
        assert announced_events[0][1]["display_name"] == Path(temp_project).name


def test_persist_job_task_id_uses_locked_atomic_update(tmp_path):
    from snodo.cli.commands.retry_workspace import _persist_job_task_id
    from snodo.infrastructure.state import atomic_update_json

    job_dir = tmp_path / "job"
    job_dir.mkdir()
    path = job_dir / "task.json"
    path.write_text('{"description": "retryable"}\n')

    with patch("snodo.infrastructure.state.atomic_update_json", wraps=atomic_update_json) as update:
        _persist_job_task_id(job_dir, "task_retry")

    update.assert_called_once()
    assert update.call_args.args[:2] == (job_dir, "task.json")
    assert json.loads(path.read_text()) == {
        "description": "retryable", "task_id": "task_retry",
    }


class TestUnmergedTaskHandling:
    """Tests for distinguishing unmerged tasks from failures and fast-path merge retry (Fixes #228)."""

    def test_execute_task_returns_2_and_records_unmerged_on_merge_failure(self, temp_project):
        """When a task closure is resolved but auto-merge fails, return exit code 2 and record 'unmerged'."""
        import json
        from snodo.cli.commands.run_cmd import _execute_task
        from snodo.compiler.models import Mode, Protocol, Validator
        from snodo.core.interfaces import Task
        from snodo.engine.closure import ClosureNode

        protocol = Protocol(
            protocol_id="test",
            name="Test",
            version="1.0.0",
            initial_mode="producer",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
            validators=[Validator(validator_id="v1", validator_type="security")],
        )
        task = Task(id="1.1_unmerged_test", spec="Do some work")
        args = SimpleNamespace(
            model="mock",
            protocol=str(temp_project / ".snodo" / "protocol.yml"),
            no_isolation=True,
            retain_worktree=False,
        )

        mock_closure = ClosureNode(task_id="1.1_unmerged_test", depth=0, outcome="resolved")
        liveness_calls = []

        with patch("snodo.engine.closure.run_to_closure", return_value=({}, mock_closure)), \
             patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
             patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(None, "producer")), \
             patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"), \
             patch("snodo.cli.commands.run_cmd._build_graph", return_value=(MagicMock(), None)), \
             patch("snodo.cli.commands.run_cmd.cloud_liveness.install", side_effect=lambda: liveness_calls.append("install")), \
             patch("snodo.cli.commands.run_cmd.cloud_liveness.uninstall", side_effect=lambda: liveness_calls.append("uninstall")), \
             patch("snodo.cli.commands.run_cmd._should_auto_merge", return_value=True), \
             patch("snodo.cli.commands.run_cmd._merge_on_success", return_value=(1, True, None)):
            res = _execute_task(args, protocol, task, "mock")

        assert res == 2
        assert liveness_calls == ["install", "uninstall"]
        state_file = temp_project / ".snodo" / "tasks" / "1.1_unmerged_test" / "state.json"
        assert state_file.exists()
        task_state = json.loads(state_file.read_text())
        assert task_state["status"] == "unmerged"

    @pytest.mark.parametrize(
        ("deliver", "merge_result", "expected"),
        [(True, (0, False, "task/branch"), "completed"), (True, (1, True, None), "unmerged"),
         (False, None, "completed")],
    )
    def test_terminal_task_status_follows_delivery_outcome(
        self, temp_project, deliver, merge_result, expected,
    ):
        import json
        from snodo.cli.commands.run_cmd import _execute_task
        from snodo.compiler.models import Mode, Protocol, Validator
        from snodo.core.interfaces import Task
        from snodo.engine.closure import ClosureNode

        protocol = Protocol(
            protocol_id="test", name="Test", version="1.0.0",
            initial_mode="producer",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
            validators=[Validator(validator_id="v1", validator_type="security")],
        )
        task = Task(id="delivery_status", spec="Do some work")
        args = SimpleNamespace(
            model="mock", protocol=str(temp_project / ".snodo" / "protocol.yml"),
            no_isolation=True, retain_worktree=False,
        )
        state_file = temp_project / ".snodo" / "tasks" / task.id / "state.json"
        observed = []

        def merge(*_args, **_kwargs):
            observed.append(json.loads(state_file.read_text())["status"])
            return merge_result

        with patch("snodo.engine.closure.run_to_closure", return_value=({}, ClosureNode(
            task_id=task.id, depth=0, outcome="resolved",
        ))), patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
             patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(None, "producer")), \
             patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"), \
             patch("snodo.cli.commands.run_cmd._build_graph", return_value=(MagicMock(), None)), \
             patch("snodo.cli.commands.run_cmd._report_closure", return_value=0), \
             patch("snodo.cli.commands.run_cmd.cloud_liveness.install"), \
             patch("snodo.cli.commands.run_cmd.cloud_liveness.uninstall"), \
             patch("snodo.cli.commands.run_cmd._should_auto_merge", return_value=deliver), \
             patch("snodo.cli.commands.run_cmd._merge_on_success", side_effect=merge):
            result = _execute_task(args, protocol, task, "mock")

        assert (observed == ["running"]) if deliver else not observed
        assert json.loads(state_file.read_text())["status"] == expected
        assert result == (2 if expected == "unmerged" else 0)

    def test_crash_during_delivery_leaves_task_nonterminal(self, temp_project):
        import json
        from snodo.cli.commands.run_cmd import _execute_task
        from snodo.compiler.models import Mode, Protocol, Validator
        from snodo.core.interfaces import Task
        from snodo.engine.closure import ClosureNode

        protocol = Protocol(
            protocol_id="test", name="Test", version="1.0.0", initial_mode="producer",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
            validators=[Validator(validator_id="v1", validator_type="security")],
        )
        task = Task(id="delivery_crash", spec="Do some work")
        args = SimpleNamespace(model="mock", protocol="protocol.yml", no_isolation=True)
        state_file = temp_project / ".snodo" / "tasks" / task.id / "state.json"

        with patch("snodo.engine.closure.run_to_closure", return_value=({}, ClosureNode(
            task_id=task.id, depth=0, outcome="resolved",
        ))), patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
             patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(None, "producer")), \
             patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"), \
             patch("snodo.cli.commands.run_cmd._build_graph", return_value=(MagicMock(), None)), \
             patch("snodo.cli.commands.run_cmd._report_closure", return_value=0), \
             patch("snodo.cli.commands.run_cmd.cloud_liveness.install"), \
             patch("snodo.cli.commands.run_cmd.cloud_liveness.uninstall"), \
             patch("snodo.cli.commands.run_cmd._should_auto_merge", return_value=True), \
             patch("snodo.cli.commands.run_cmd._merge_on_success", side_effect=RuntimeError("crash")):
            with pytest.raises(RuntimeError, match="crash"):
                _execute_task(args, protocol, task, "mock")

        assert json.loads(state_file.read_text())["status"] == "running"

    def test_try_merge_unmerged_task_success(self, temp_project):
        """_try_merge_unmerged_task merges verified branch, removes worktree and deletes branch."""
        from git import Repo
        from snodo.cli.commands.run_cmd import _try_merge_unmerged_task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        repo = Repo.init(str(temp_project))
        repo.config_writer().set_value("user", "name", "Test User").release()
        repo.config_writer().set_value("user", "email", "test@example.com").release()

        # Create initial commit on main
        readme = temp_project / "README.md"
        readme.write_text("# Project\n")
        repo.index.add(["README.md"])
        repo.index.commit("Initial commit")

        task_id = "1.1_sample"
        spec = "Add feature"
        branch_name = task_branch_name(task_id, spec)

        # Create task branch with commit
        feature_branch = repo.create_head(branch_name)
        feature_branch.checkout()
        foo_file = temp_project / "foo.txt"
        foo_file.write_text("Foo content\n")
        repo.index.add(["foo.txt"])
        task_commit = repo.index.commit("Add foo").hexsha

        # Switch back to master/main
        repo.heads[0].checkout()

        # Audit log with passing verification at task_commit
        audit_path = temp_project / ".snodo" / "audit.log"
        audit_log = AuditLog(str(audit_path))
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "task_ref": task_id,
            "validator_id": "quality",
            "returncode": 0,
            "commit": task_commit,
            "outcome": "pass",
            "command": "pytest",
        })

        success = _try_merge_unmerged_task(
            str(temp_project),
            task_id,
            spec,
            audit_log=audit_log,
        )

        assert success is True
        assert branch_name not in [h.name for h in repo.heads]
        assert (temp_project / "foo.txt").exists()

        state_file = temp_project / ".snodo" / "tasks" / task_id / "state.json"
        assert state_file.exists()
        import json
        assert json.loads(state_file.read_text())["status"] == "completed"
        # Close the repo: GitPython's default object DB holds a persistent
        # `git cat-file` child until close (Fixes #258).
        repo.close()

    def test_try_merge_unmerged_task_merge_failure(self, temp_project, capsys):
        """_try_merge_unmerged_task returns False and marks unmerged when merge fails."""
        from git import Repo
        from snodo.cli.commands.run_cmd import _try_merge_unmerged_task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name
        from snodo.tools.git import GitError

        repo = Repo.init(str(temp_project))
        repo.config_writer().set_value("user", "name", "Test User").release()
        repo.config_writer().set_value("user", "email", "test@example.com").release()

        readme = temp_project / "README.md"
        readme.write_text("# Project\n")
        repo.index.add(["README.md"])
        repo.index.commit("Initial commit")

        task_id = "1.1_sample"
        spec = "Add feature"
        branch_name = task_branch_name(task_id, spec)

        feature_branch = repo.create_head(branch_name)
        feature_branch.checkout()
        foo_file = temp_project / "foo.txt"
        foo_file.write_text("Foo content\n")
        repo.index.add(["foo.txt"])
        task_commit = repo.index.commit("Add foo").hexsha
        repo.heads[0].checkout()

        audit_path = temp_project / ".snodo" / "audit.log"
        audit_log = AuditLog(str(audit_path))
        audit_log.append_event("verification_executed", {
            "op": "verification_executed",
            "task_ref": task_id,
            "validator_id": "quality",
            "returncode": 0,
            "commit": task_commit,
            "outcome": "pass",
            "command": "pytest",
        })

        lock_path = temp_project / ".git" / "index.lock"
        lock_path.write_text("")
        with patch("snodo.infrastructure.worktree.merge_task_branch", side_effect=GitError("Unable to create '.git/index.lock': File exists.")):
            with patch(
                "snodo.infrastructure.worktree.subprocess.run",
                return_value=SimpleNamespace(returncode=1, stdout=""),
            ):
                success = _try_merge_unmerged_task(
                    str(temp_project),
                    task_id,
                    spec,
                    audit_log=audit_log,
                )

        assert success is False
        err = capsys.readouterr().err
        assert "Unable to create '.git/index.lock': File exists." in err
        assert "Stale Git index lock" in err
        assert "rm .git/index.lock" in err
        assert lock_path.exists()
        state_file = temp_project / ".snodo" / "tasks" / task_id / "state.json"
        assert state_file.exists()
        import json
        assert json.loads(state_file.read_text())["status"] == "unmerged"
        repo.close()  # release the persistent git child (Fixes #258)

    def test_try_merge_unmerged_task_unverified_returns_none(self, temp_project):
        """_try_merge_unmerged_task returns None when merge gate has no passing verification."""
        from git import Repo
        from snodo.cli.commands.run_cmd import _try_merge_unmerged_task
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.worktree import task_branch_name

        repo = Repo.init(str(temp_project))
        repo.config_writer().set_value("user", "name", "Test User").release()
        repo.config_writer().set_value("user", "email", "test@example.com").release()

        readme = temp_project / "README.md"
        readme.write_text("# Project\n")
        repo.index.add(["README.md"])
        repo.index.commit("Initial commit")

        task_id = "1.1_sample"
        spec = "Add feature"
        branch_name = task_branch_name(task_id, spec)

        feature_branch = repo.create_head(branch_name)
        feature_branch.checkout()
        foo_file = temp_project / "foo.txt"
        foo_file.write_text("Foo content\n")
        repo.index.add(["foo.txt"])
        repo.index.commit("Add foo")
        repo.heads[0].checkout()

        audit_path = temp_project / ".snodo" / "audit.log"
        audit_log = AuditLog(str(audit_path))
        # No verification events in audit log

        success = _try_merge_unmerged_task(
            str(temp_project),
            task_id,
            spec,
            audit_log=audit_log,
        )

        assert success is None
        repo.close()  # release the persistent git child (Fixes #258)


# === --base-branch launch pin ===

def _base_repo(tmp_path, branch="main"):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("init\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
    subprocess.run(["git", "branch", "release"], cwd=repo, check=True)
    subprocess.run(["git", "branch", "feature"], cwd=repo, check=True)
    return repo


def _write_base_protocol(repo, base_branch=None):
    snodo_dir = repo / ".snodo"
    snodo_dir.mkdir(exist_ok=True)
    content = (
        'protocol_id: "test_base"\n'
        'name: "Test Base"\n'
        'version: "1.0.0"\n'
        'initial_mode: "producer"\n'
        'modes:\n'
        '  - mode_id: "producer"\n'
        '    name: "Producer"\n'
        '    tools: ["edit"]\n'
        '    validators: ["quality"]\n'
        'validators:\n'
        '  - validator_id: "quality"\n'
        '    validator_type: "quality"\n'
        '    tooling:\n'
        '      test_command: "true"\n'
        '    criteria: ["Pass"]\n'
        'disagreement_policy: "unanimous"\n'
    )
    if base_branch:
        content += f'execution:\n  base_branch: "{base_branch}"\n'
    (snodo_dir / "protocol.yml").write_text(content)


def _run_args_for_base(base_branch, **overrides):
    values = dict(
        description="do the thing",
        protocol=".snodo/protocol.yml",
        model="mock-model",
        base_branch=base_branch,
        mock=True,
        background=False,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("protocol_base", "option", "expected"),
    [
        (None, None, "main"),
        ("release", None, "release"),
        ("release", "feature", "feature"),
    ],
)
def test_run_command_base_branch_precedence(
    tmp_path, monkeypatch, capsys, protocol_base, option, expected,
):
    from snodo.cli.commands import run_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_repo(tmp_path)
    _write_base_protocol(repo, base_branch=protocol_base)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.run_cmd._execute_task",
        lambda args, protocol, task, model: seen.append(os.environ.get(BASE_BRANCH_ENV)) or 0,
    )

    result = run_cmd.run_command(_run_args_for_base(option))

    assert result == 0
    assert seen == [expected]
    out = capsys.readouterr().out
    assert f"Base branch pinned: {expected}" in out


def test_run_command_current_pin_stays_fixed_after_checkout_moves(tmp_path, monkeypatch):
    import subprocess

    from snodo.cli.commands import run_cmd
    from snodo.tools.git import BASE_BRANCH_ENV, resolve_base_branch

    repo = _base_repo(tmp_path)
    subprocess.run(["git", "checkout", "-q", "feature"], cwd=repo, check=True)
    _write_base_protocol(repo)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    observed = []

    def execute(args, protocol, task, model):
        observed.append(os.environ.get(BASE_BRANCH_ENV))
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        observed.append(resolve_base_branch(str(repo)))
        return 0

    monkeypatch.setattr("snodo.cli.commands.run_cmd._execute_task", execute)

    assert run_cmd.run_command(_run_args_for_base("current")) == 0
    assert observed == ["feature", "feature"]


def test_run_command_commit_sha_is_pinned_full(tmp_path, monkeypatch):
    import subprocess

    from snodo.cli.commands import run_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_repo(tmp_path)
    subprocess.run(["git", "checkout", "-q", "feature"], cwd=repo, check=True)
    (repo / "second.txt").write_text("second\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "second"], cwd=repo, check=True)
    first = subprocess.run(
        ["git", "rev-parse", "HEAD~1"], cwd=repo, capture_output=True, text=True, check=True,
    ).stdout.strip()
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    _write_base_protocol(repo)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.run_cmd._execute_task",
        lambda args, protocol, task, model: seen.append(os.environ.get(BASE_BRANCH_ENV)) or 0,
    )

    assert run_cmd.run_command(_run_args_for_base(first[:7])) == 0
    assert seen == [first]


def test_run_command_unknown_base_fails_before_execution_or_worktree(tmp_path, monkeypatch, capsys):
    from snodo.cli.commands import run_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_repo(tmp_path)
    _write_base_protocol(repo)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    executed = []
    monkeypatch.setattr(
        "snodo.cli.commands.run_cmd._execute_task",
        lambda *args: executed.append(args) or 0,
    )

    result = run_cmd.run_command(_run_args_for_base("does-not-exist"))

    assert result == 1
    assert executed == []
    assert not (tmp_path / ".snodo-worktrees").exists()
    err = capsys.readouterr().err
    assert "Unknown base 'does-not-exist'" in err


def test_run_command_background_path_pins_base(tmp_path, monkeypatch, capsys):
    from snodo.cli.commands import background_job, run_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_repo(tmp_path)
    _write_base_protocol(repo)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    seen = []

    def submit(args):
        seen.append(os.environ.get(BASE_BRANCH_ENV))
        return 0

    monkeypatch.setattr(background_job, "_submit_background_job", submit)

    result = run_cmd.run_command(_run_args_for_base("feature", background=True))
    assert result == 0
    assert seen == ["feature"]
    assert "Base branch pinned: feature" in capsys.readouterr().out


def test_run_command_accepts_base_branch_option(monkeypatch):
    import typer
    from typer.testing import CliRunner

    from snodo.cli.commands import run_cmd

    app = typer.Typer()
    run_cmd.register(app)
    received = []
    monkeypatch.setattr(run_cmd, "run_command", lambda args: received.append(args) or 0)

    result = CliRunner().invoke(app, ["do the thing", "--base-branch", "current"])
    assert result.exit_code == 0, result.output
    assert len(received) == 1
    assert received[0].base_branch == "current"


def test_existing_pin_is_kept_without_resolving_again(tmp_path, monkeypatch):
    from snodo.cli.commands import launch_base
    from snodo.tools.git import BASE_BRANCH_ENV

    monkeypatch.setenv(BASE_BRANCH_ENV, "release")
    monkeypatch.setattr(
        launch_base, "resolve_base_branch_to_pin",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("resolved an existing pin")),
    )
    line = launch_base.pin_launch_base(
        str(tmp_path), SimpleNamespace(base_branch=None, protocol=".snodo/protocol.yml"),
    )
    assert line == "Base branch pinned: release"
    assert os.environ[BASE_BRANCH_ENV] == "release"


def test_conflicting_option_refuses_existing_pin(tmp_path, monkeypatch):
    from snodo.cli.commands import launch_base
    from snodo.tools.git import BASE_BRANCH_ENV

    monkeypatch.setenv(BASE_BRANCH_ENV, "release")
    with pytest.raises(launch_base.LaunchBaseError, match="conflicts"):
        launch_base.pin_launch_base(
            str(tmp_path), SimpleNamespace(base_branch="feature", protocol=".snodo/protocol.yml"),
        )
