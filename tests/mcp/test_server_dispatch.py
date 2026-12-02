"""Characterization tests for missing ProtocolMCPServer dispatch branches.

Covers server.py lines:
  116-117  _resolve_provider exception → returns None
  201-215  call_tool dispatch for handler-backed tools
  292, 296 _dispatch_tool error branches
  327-329  _handle_validate_task test-runner exception path
  393, 413, 426  _handle_dispatch_task mode_id / consumed / coding_model
  435-471  _handle_retry_job full path
"""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from snodo.compiler.models import Protocol
from snodo.mcp.server import MCPError, ProtocolMCPServer

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

# Protocol with edit (→ list_models, resolve_model, recon, get_recon_status,
# get_recon_results) + decide (→ propose_adjudicate, propose_set_model) +
# dispatch (→ dispatch_task, get_job_status, list_jobs, get_job_logs, retry_job)
FULL_PROTOCOL_DATA = {
    "protocol_id": "test",
    "name": "Full Test",
    "version": "1.0.0",
    "modes": [
        {
            "mode_id": "full",
            "name": "Full",
            "tools": ["edit", "decide", "dispatch"],
            "validators": ["security"],
        },
    ],
    "validators": [
        {"validator_id": "security", "validator_type": "security"},
    ],
    "disagreement_policy": "unanimous",
    "initial_mode": "full",
}


@pytest.fixture
def protocol():
    return Protocol(**FULL_PROTOCOL_DATA)


@pytest.fixture
def project_dir():
    d = tempfile.mkdtemp()
    subprocess.run(["git", "init"], cwd=d, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"], cwd=d, capture_output=True, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=d, capture_output=True, check=True
    )
    (Path(d) / "README.md").write_text("test")
    subprocess.run(["git", "add", "."], cwd=d, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=d, capture_output=True, check=True
    )
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def server(protocol, project_dir):
    return ProtocolMCPServer(protocol, project_dir)


@pytest.fixture
def server_with_mode(protocol, project_dir):
    return ProtocolMCPServer(protocol, project_dir, mode_id="full")


# ---------------------------------------------------------------------------
# _resolve_provider exception → returns None (lines 116-117)
# ---------------------------------------------------------------------------

class TestResolveProvider:
    def test_detect_provider_exception_returns_none(self, protocol, project_dir):
        """Lines 116-117: if detect_provider raises, _resolve_provider returns None."""
        with patch(
            "snodo.providers.registry.detect_provider",
            side_effect=RuntimeError("no provider"),
        ):
            srv = ProtocolMCPServer(protocol, project_dir)
        # PrMCP still initialised (with provider=None), server did not raise
        assert srv.pr is not None

    def test_resolve_provider_direct_exception(self, protocol, project_dir):
        """Call _resolve_provider directly with a patched detect_provider that raises."""
        srv = ProtocolMCPServer(protocol, project_dir)
        with patch(
            "snodo.providers.registry.detect_provider",
            side_effect=Exception("registry gone"),
        ):
            result = srv._resolve_provider()
        assert result is None


# ---------------------------------------------------------------------------
# call_tool dispatch: handler-backed meta-tools (lines 201-215)
# ---------------------------------------------------------------------------

class TestCallToolDispatchBranches:
    def test_list_models_routed(self, server):
        mock_result = {"models": []}
        server._model_handler.handle_list_models = MagicMock(return_value=mock_result)
        result = server.call_tool("list_models", {})
        server._model_handler.handle_list_models.assert_called_once_with({})
        assert result == mock_result

    def test_resolve_model_routed(self, server):
        mock_result = {"status": "exact_match", "model": "claude-sonnet"}
        server._model_handler.handle_resolve_model = MagicMock(return_value=mock_result)
        result = server.call_tool("resolve_model", {"query": "sonnet"})
        server._model_handler.handle_resolve_model.assert_called_once()
        assert result["status"] == "exact_match"

    def test_propose_adjudicate_routed(self, server):
        mock_result = {"status": "pending", "task_id": "t1", "instruction": "...", "proposal": {}}
        server._decision_handler.handle_propose_adjudicate = MagicMock(return_value=mock_result)
        result = server.call_tool("propose_adjudicate", {
            "task_id": "t1",
            "validator_id": "sec",
            "decision": "proceed",
            "justification": "ok",
        })
        server._decision_handler.handle_propose_adjudicate.assert_called_once()
        assert result["status"] == "pending"

    def test_propose_set_model_routed(self, server):
        mock_result = {"status": "pending", "task_id": "t1", "instruction": "...", "proposal": {}}
        server._decision_handler.handle_propose_set_model = MagicMock(return_value=mock_result)
        server.call_tool("propose_set_model", {
            "task_id": "t1",
            "proposed_model": "gpt-4o",
            "scope": "coder",
            "justification": "ok",
        })
        server._decision_handler.handle_propose_set_model.assert_called_once()

    def test_recon_routed(self, server):
        mock_result = {"recon_id": "r1", "status": "running", "agents": ["default"], "query": "q"}
        server._recon_handler.handle_recon = MagicMock(return_value=mock_result)
        result = server.call_tool("recon", {"query": "q", "paths": ["./"]})
        server._recon_handler.handle_recon.assert_called_once()
        assert result["recon_id"] == "r1"

    def test_get_recon_status_routed(self, server):
        mock_result = {"status": "running"}
        server._recon_handler.handle_get_recon_status = MagicMock(return_value=mock_result)
        server.call_tool("get_recon_status", {"recon_id": "r1"})
        server._recon_handler.handle_get_recon_status.assert_called_once()

    def test_get_recon_results_routed(self, server):
        mock_result = {"results": []}
        server._recon_handler.handle_get_recon_results = MagicMock(return_value=mock_result)
        server.call_tool("get_recon_results", {"recon_id": "r1"})
        server._recon_handler.handle_get_recon_results.assert_called_once()

    def test_retry_job_routed(self, server):
        """retry_job is routed with no token held (ADR 047)."""
        assert server._validation_token is None
        mock_result = {"status": "accepted", "job_id": "j2", "task_id": "t1", "description": "d"}
        server._handle_retry_job = MagicMock(return_value=mock_result)
        server.call_tool("retry_job", {"job_id": "j1"})
        server._handle_retry_job.assert_called_once()


# ---------------------------------------------------------------------------
# _dispatch_tool error branches (lines 292, 296)
# ---------------------------------------------------------------------------

class TestDispatchToolErrors:
    def test_no_backing_mcp_raises(self, server):
        """Schema with mcp=None → MCPError 'No backing MCP'."""
        schema = {"mcp": None, "method": "some_method"}
        with pytest.raises(MCPError, match="No backing MCP"):
            server._dispatch_tool("phantom_tool", schema, {})

    def test_method_not_found_raises(self, server):
        """Schema with valid mcp but nonexistent method → MCPError 'Method ... not found'."""
        schema = {
            "mcp": "workspace",
            "method": "nonexistent_method_xyz",
        }
        with pytest.raises(MCPError, match="Method nonexistent_method_xyz not found"):
            server._dispatch_tool("ghost_tool", schema, {})


# ---------------------------------------------------------------------------
# _handle_validate_task: no test-runner injection (quorum parity with engine)
# ---------------------------------------------------------------------------

class TestValidateTaskNoTestInjection:
    def test_no_test_runner_result_injected(self, server):
        """validate_task must not inject a test_runner result — the quorum is
        exactly the protocol's declared validators (engine/MCP parity)."""
        with patch(
            "snodo.validators.runner.resolve_validator_completion",
            return_value=(MagicMock(), "mock-model", MagicMock(max_tokens=1500, max_tool_turns=6)),
        ), patch(
            "snodo.validators.llm_validator.supports_response_schema", return_value=False
        ):
            result = server._handle_validate_task({"task_id": "t-crash"})
        ids = {r["validator_id"] for r in result["results"]}
        assert "test_runner" not in ids
        assert ids == {"security"}


# ---------------------------------------------------------------------------
# _handle_dispatch_task: mode_id, consumed, coding_model branches (393, 413, 426)
# ---------------------------------------------------------------------------

class TestDispatchTaskBranches:
    def _make_server_with_mode(self, protocol, project_dir):
        return ProtocolMCPServer(protocol, project_dir, mode_id="full")

    def test_mode_id_added_to_task_args(self, protocol, project_dir):
        """Line 393: mode_id set → task_args['mode'] = mode_id."""
        srv = self._make_server_with_mode(protocol, project_dir)
        captured = {}
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.side_effect = lambda args: (captured.update(args) or "j1")
            srv._handle_dispatch_task({"task_spec": "do something"})
        assert captured.get("mode") == "full"

    def test_no_token_to_consume_consumed_false(self, protocol, project_dir):
        """Line 413: no existing token → consumed=False, no token_consumed audit."""
        srv = ProtocolMCPServer(protocol, project_dir)
        audit_calls = []
        srv._audit_log = MagicMock()
        srv._audit_log.append_event.side_effect = lambda et, d: audit_calls.append(et)
        srv._validation_token = None  # no token

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j-notokenconsumed"
            srv._handle_dispatch_task({"task_spec": "spec without token"})
        # token_consumed event should NOT have been emitted
        assert "token_consumed" not in audit_calls

    def test_coding_model_added_to_result(self, protocol, project_dir):
        """Line 426: coding_model provided → included in return dict."""
        srv = ProtocolMCPServer(protocol, project_dir)
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j-model"
            result = srv._handle_dispatch_task({
                "task_spec": "spec",
                "coding_model": "gpt-4o-mini",
            })
        assert result["coding_model"] == "gpt-4o-mini"

    def test_no_coding_model_not_in_result(self, protocol, project_dir):
        """coding_model omitted → not in result dict."""
        srv = ProtocolMCPServer(protocol, project_dir)
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j-nomodel"
            result = srv._handle_dispatch_task({"task_spec": "spec"})
        assert "coding_model" not in result


# ---------------------------------------------------------------------------
# _handle_retry_job — full path (lines 435-471)
# ---------------------------------------------------------------------------

class TestHandleRetryJob:
    def test_missing_job_id_raises(self, server):
        with pytest.raises(MCPError, match="retry_job requires job_id"):
            server._handle_retry_job({})

    def test_missing_task_json_raises(self, server, project_dir):
        """If task.json doesn't exist → MCPError."""
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = Path(project_dir) / "nonexistent"
            with pytest.raises(MCPError, match="No task.json found"):
                server._handle_retry_job({"job_id": "j-missing"})

    def test_invalid_task_json_raises(self, server, project_dir, tmp_path):
        """If task.json contains invalid JSON → MCPError."""
        job_dir = tmp_path / "j-bad"
        job_dir.mkdir()
        (job_dir / "task.json").write_text("{{invalid")
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            with pytest.raises(MCPError, match="Error reading task.json"):
                server._handle_retry_job({"job_id": "j-bad"})

    def test_success_original_spec(self, server, tmp_path):
        """Successful retry with original spec."""
        job_dir = tmp_path / "j-ok"
        job_dir.mkdir()
        task_data = {"task_id": "original-task", "description": "implement feature X"}
        (job_dir / "task.json").write_text(json.dumps(task_data))
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.return_value = "j-retry-1"
            result = server._handle_retry_job({"job_id": "j-ok"})
        assert result["status"] == "accepted"
        assert result["job_id"] == "j-retry-1"
        assert result["task_id"] == "original-task"
        assert result["description"] == "implement feature X"
        assert set(result) == {"status", "job_id", "task_id", "description", "spec_action", "worktree_action", "instruction"}
        assert "snodo logs j-retry-1 --watch" in result["instruction"]

    def test_success_revised_spec(self, server, tmp_path):
        """Successful retry with revised spec overrides original."""
        job_dir = tmp_path / "j-rev"
        job_dir.mkdir()
        task_data = {"task_id": "orig-task", "description": "old spec"}
        (job_dir / "task.json").write_text(json.dumps(task_data))
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.return_value = "j-retry-2"
            result = server._handle_retry_job({
                "job_id": "j-rev",
                "revised_spec": "revised spec with fix",
            })
        assert result["description"] == "revised spec with fix"

    def test_mode_id_added_to_retry_task_args(self, protocol, project_dir, tmp_path):
        """If server has mode_id, it's included in the retry task args."""
        srv = ProtocolMCPServer(protocol, project_dir, mode_id="full")
        job_dir = tmp_path / "j-mode"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(
            json.dumps({"task_id": "t1", "description": "spec"})
        )
        captured = {}
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.side_effect = lambda a: (captured.update(a) or "j-mode-retry")
            srv._handle_retry_job({"job_id": "j-mode"})
        assert captured.get("mode") == "full"

    # --- retry spec shapes: the MCP surface must not diverge from the CLI ---

    def test_bare_retry_keeps_the_recorded_spec(self, server, tmp_path):
        """No spec argument is a bare retry: the spec on record is dispatched."""
        job_dir = tmp_path / "j-bare"
        job_dir.mkdir()
        original = "sixty lines of specification\n- constraint one\n- constraint two"
        (job_dir / "task.json").write_text(
            json.dumps({"task_id": "t-bare", "description": original})
        )
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.return_value = "j-bare-2"
            result = server._handle_retry_job({"job_id": "j-bare"})
        assert result["description"] == original
        assert result["spec_action"] == "unchanged"

    def test_retry_reuses_task_worktree_and_fresh_start_uses_new_identity(self, server, tmp_path):
        job_dir = tmp_path / "j-continue"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(json.dumps({
            "task_id": "t-continue", "description": "root spec",
            "worktree_path": str(tmp_path / "prior-worktree"),
        }))
        captured = {}
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.side_effect = lambda args: (captured.update(args) or "j-next")
            result = server._handle_retry_job({"job_id": "j-continue"})
        assert captured["task_id"] == "t-continue"
        assert captured["retry_task_id"] == "t-continue"
        assert captured["description"] == "root spec"
        assert result["spec_action"] == "unchanged"

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.side_effect = lambda args: (captured.update(args) or "j-fresh")
            server._handle_retry_job({"job_id": "j-continue", "fresh_start": True})
        assert captured["task_id"].startswith("t-continue_fresh_")
        assert captured["retry_task_id"] is None

    def test_retry_schema_documents_fresh_start(self):
        from snodo.mcp.tools import TOOL_REGISTRY

        schema = TOOL_REGISTRY["retry_job"]
        assert "fresh_start" in schema["inputSchema"]["properties"]
        assert "main" in schema["description"]

    def test_append_spec_adds_guidance_on_top(self, server, tmp_path):
        """append_spec annotates the recorded spec; it never stands in for it."""
        job_dir = tmp_path / "j-append"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(
            json.dumps({"task_id": "t-ap", "description": "the original spec"})
        )
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.return_value = "j-append-2"
            result = server._handle_retry_job({
                "job_id": "j-append",
                "append_spec": "also: the provider needs an extra header",
            })
        assert result["description"] == "the original spec\n\nalso: the provider needs an extra header"
        assert result["spec_action"] == "appended"

    def test_revised_spec_replaces_and_is_audited(self, server, protocol, project_dir, tmp_path):
        """Replacement stays available, and the discarded spec stays recoverable."""
        from snodo.infrastructure.audit import AuditLog

        audit = AuditLog(str(tmp_path / "audit.log"))
        srv = ProtocolMCPServer(protocol, project_dir, audit_log=audit)
        job_dir = tmp_path / "j-rev-audit"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(
            json.dumps({"task_id": "t-rev", "description": "the original spec"})
        )
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.return_value = "j-rev-2"
            result = srv._handle_retry_job({
                "job_id": "j-rev-audit",
                "revised_spec": "a replacement",
            })
        assert result["description"] == "a replacement"
        assert result["spec_action"] == "replaced"
        events = audit.get_history("spec_replaced")
        assert events[0].data["previous_spec"] == "the original spec"
        assert events[0].data["new_spec"] == "a replacement"

    def test_append_and_revised_together_raises(self, server, tmp_path):
        """Two contradictory statements about the spec are refused, not guessed."""
        job_dir = tmp_path / "j-both"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(
            json.dumps({"task_id": "t-both", "description": "spec"})
        )
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            with pytest.raises(MCPError, match="not both"):
                server._handle_retry_job({
                    "job_id": "j-both",
                    "append_spec": "guidance",
                    "revised_spec": "replacement",
                })

    def test_revised_spec_that_matches_the_record_is_no_revision(self, server, protocol, project_dir, tmp_path):
        """Handing back the recorded spec changes nothing and is not audited as a
        replacement — otherwise a plain retry reads as a destroyed spec."""
        from snodo.infrastructure.audit import AuditLog

        audit = AuditLog(str(tmp_path / "audit-match.log"))
        srv = ProtocolMCPServer(protocol, project_dir, audit_log=audit)
        job_dir = tmp_path / "j-same"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(
            json.dumps({"task_id": "t-same", "description": "the   original\nspec"})
        )
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.return_value = "j-same-2"
            result = srv._handle_retry_job({
                "job_id": "j-same",
                "revised_spec": "the original spec",
            })
        assert result["spec_action"] == "unchanged"
        assert result["description"] == "the   original\nspec"
        assert not audit.get_history("spec_replaced")

    def test_retry_tool_schema_offers_the_three_shapes(self):
        """The advertised schema matches the CLI: bare, additive, replacing."""
        from snodo.mcp.tools import TOOL_REGISTRY

        schema = TOOL_REGISTRY["retry_job"]["inputSchema"]["properties"]
        assert {"job_id", "append_spec", "revised_spec"} <= set(schema)
        description = TOOL_REGISTRY["retry_job"]["description"]
        assert "default the task keeps the specification" in description

    def test_plan_run_job_is_refused_by_the_task_retry_path(self, server, tmp_path):
        """A plan run has no task spec; retrying it as a task is refused.

        It is a whole-plan action, not one task's spec, so the retry path
        says so rather than re-running the plan as though it were a task.
        """
        job_dir = tmp_path / "j-plan"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(
            json.dumps({"plan_name": "ship", "cwd": str(tmp_path)})
        )
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            with pytest.raises(MCPError, match="plan run, not a task") as exc_info:
                server._handle_retry_job({"job_id": "j-plan"})
            MockJM.return_value.submit.assert_not_called()
        assert "Fix the task spec and re-run the plan with run_plan" in str(exc_info.value)

    def test_queue_run_job_is_refused_and_can_be_resumed(self, server, tmp_path):
        job_dir = tmp_path / "j-queue"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(json.dumps({
            "queue_run": True, "queues": "default",
            "description": "Run queue(s): default",
        }))
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = job_dir
            with pytest.raises(MCPError, match="queue run, not a task") as exc_info:
                server._handle_retry_job({"job_id": "j-queue"})
            MockJM.return_value.submit.assert_not_called()
        assert "calling queue_run again" in str(exc_info.value)


class TestRetryPlanChildLineage:
    def test_retry_carries_plan_lineage_and_plain_retry_does_not(self, server, tmp_path):
        job_dir = tmp_path / "j-child"
        job_dir.mkdir()
        lineage = {"task_plan": "release", "task_wave": 2, "parent_job": "j-plan", "base": "snodo/plan/release/j-plan"}
        (job_dir / "task.json").write_text(json.dumps({"task_id": "t-child", "description": "task spec", **lineage}))
        captured = {}
        with patch("snodo.jobs.JobManager") as MockJM, patch("snodo.jobs.index_plan_jobs", return_value=("j-plan", {})), patch("git.Repo") as Repo:
            Repo.return_value.references = [type("Ref", (), {"name": lineage["base"]})()]
            MockJM.return_value._job_dir.return_value = job_dir
            MockJM.return_value.submit.side_effect = lambda args: (captured.update(args) or "j-retry")
            server._handle_retry_job({"job_id": "j-child"})
        assert {key: captured[key] for key in lineage} == lineage

        plain_dir = tmp_path / "j-plain"
        plain_dir.mkdir()
        captured.clear()
        (plain_dir / "task.json").write_text(json.dumps({"task_id": "t-plain", "description": "plain"}))
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value._job_dir.return_value = plain_dir
            MockJM.return_value.submit.side_effect = lambda args: (captured.update(args) or "j-plain-retry")
            server._handle_retry_job({"job_id": "j-plain"})
        assert not set(lineage).intersection(captured)

    def test_retry_refuses_superseded_plan_child_with_reason(self, server, tmp_path):
        job_dir = tmp_path / "j-stale-child"
        job_dir.mkdir()
        (job_dir / "task.json").write_text(json.dumps({"task_id": "t-child", "description": "task spec", "task_plan": "release", "task_wave": 2, "parent_job": "j-old", "base": "snodo/plan/release/j-old"}))
        with patch("snodo.jobs.JobManager") as MockJM, patch("snodo.jobs.index_plan_jobs", return_value=("j-new", {})):
            MockJM.return_value._job_dir.return_value = job_dir
            with pytest.raises(MCPError, match="no longer the latest"):
                server._handle_retry_job({"job_id": "j-stale-child"})
            MockJM.return_value.submit.assert_not_called()
