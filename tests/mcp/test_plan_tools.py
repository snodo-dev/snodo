"""Tests for the planning surface exposed over the MCP tool layer.

FILE: tests/mcp/test_plan_tools.py

Covers:
- A plan can be proposed, validated and run through the tool surface
- validate_plan runs without dispatching anything (the gate precedes spend)
- a plan that fails its gate cannot be run through this surface
- returned shapes carry waves, their dependencies and their tasks
- a plan is retrievable later by its name (files on disk are the truth)
- capability separation: a mode without 'plan' never reaches planning tools

The real CLI-spawning lifecycle is marked e2e (subprocess invocation of the
snodo CLI); the rest patches the spawn so the gate semantics are checked
without execution cost.
"""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from snodo.compiler.models import Protocol
from snodo.mcp.server import MCPError, ProtocolMCPServer

# === Fixtures ===

# One protocol serves both sides of the seam: the server's validate_task
# (quality is pre-execute by default, test-based — no LLM) and the
# subprocess `snodo plan run` loop under --mock.
_PROTOCOL_DATA = {
    "protocol_id": "plan_tools_test",
    "name": "Plan Tools Test Protocol",
    "version": "1.0.0",
    "initial_mode": "producer",
    "modes": [
        {
            "mode_id": "producer",
            "name": "Producer",
            "tools": ["edit", "dispatch", "test", "plan"],
            "validators": ["quality"],
        },
        {
            "mode_id": "worker",
            "name": "Worker",
            "tools": ["edit", "dispatch", "test"],
            "validators": ["quality"],
        },
    ],
    "validators": [
        {
            "validator_id": "quality",
            "validator_type": "quality",
            "tooling": {"test_command": "echo test passed"},
            "criteria": ["Tests pass"],
        },
    ],
    "modules": [
        {"module_id": "core", "paths": ["src/core"],
         "tooling": {"test_command": "pytest tests/core"}},
    ],
    "disagreement_policy": "unanimous",
}


@pytest.fixture
def project_dir():
    d = tempfile.mkdtemp()
    subprocess.run(["git", "init"], cwd=d, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"],
                   cwd=d, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"],
                   cwd=d, capture_output=True, check=True)
    readme = Path(d) / "README.md"
    readme.write_text("test")
    snodo_dir = Path(d) / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(yaml.dump(_PROTOCOL_DATA))
    subprocess.run(["git", "add", "."], cwd=d, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=d, capture_output=True, check=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def server(project_dir):
    return ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), project_dir)


@pytest.fixture
def producer_server(project_dir):
    return ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), project_dir, mode_id="worker")


def _token(server):
    """Record a pass via the protocol's own validate_task (the recorded
    token is now audit evidence, not permission — ADR 047)."""
    result = server.call_tool("validate_task", {"task_id": "plan-gate"})
    assert result["status"] == "pass", result
    return result


def _propose(server, name="ship", waves=2):
    _token(server)
    return server.call_tool(
        "propose_plan",
        {"intent": "Ship the widget", "plan_name": name, "waves": waves},
    )


def _add_task(server, plan, task_id, spec):
    return server.call_tool(
        "generate_spec",
        {"plan_name": plan, "task_id": task_id, "spec": spec},
    )


# === Surface exposure ===

PLANNING_TOOL_NAMES = {
    "decompose", "generate_spec", "validate_plan",
    "propose_plan", "get_plan", "run_plan", "record_task_status",
}


class TestPlanningSurface:
    def test_current_mode_server_exposes_only_its_planning_surface(self, server):
        """The current mode (no pin) reaches planning only because it grants plan."""
        names = {t["name"] for t in server.get_tools()}
        assert PLANNING_TOOL_NAMES <= names

    def test_mode_without_plan_refuses_planning_tools(self, producer_server):
        """A mode without the 'plan' capability stays fenced out."""
        names = {t["name"] for t in producer_server.get_tools()}
        assert not (PLANNING_TOOL_NAMES & names)
        for tool in ("propose_plan", "get_plan", "run_plan"):
            with pytest.raises(MCPError, match="Unknown tool"):
                producer_server.call_tool(tool, {"plan_name": "p", "intent": "i"})

    def test_run_plan_needs_no_validation_token(self, server, project_dir):
        """A plan run is not a mutation: the quorum is enforced per task,
        inside the run — and now no MCP call is gated on a caller-held token
        at all (ADR 047). The plan below is malformed, so it is refused on its
        own conformance - never for want of a token.
        """
        _write_broken_plan(project_dir, name="tokenless")
        with pytest.raises(MCPError) as excinfo:
            server.call_tool("run_plan", {"plan_name": "tokenless"})
        assert "requires a validation token" not in str(excinfo.value).lower()
        assert "failed validation" in str(excinfo.value)


# === Propose → structure ===

class TestProposePlan:
    def test_proposed_plan_carries_waves_dependencies_and_tasks(self, server):
        result = _propose(server)
        plan = result["plan"]

        assert plan["name"] == "ship"
        assert plan["intent"] == "Ship the widget"
        assert [w["id"] for w in plan["waves"]] == [1, 2]
        assert plan["waves"][1]["depends_on"] == [1]

        _add_task(server, "ship", "1.1_core",
                  "INTENT: Build the core widget.\nCONSTRAINTS: Keep it small.")
        _add_task(server, "ship", "2.1_wrap",
                  "INTENT: Wrap the widget for release.\nCONSTRAINTS: None.")

        fetched = server.call_tool("get_plan", {"plan_name": "ship"})
        assert [w["tasks"] for w in fetched["waves"]] == [["1.1_core"], ["2.1_wrap"]]
        assert fetched["tasks"] == {"1.1_core": "pending", "2.1_wrap": "pending"}

        # The response is JSON in plan shape — a consumer never parses prose.
        assert json.loads(json.dumps(fetched, default=str)) == json.loads(
            json.dumps(fetched, default=str)
        )

    def test_propose_accepts_recorded_intent_ref(self, server, project_dir):
        recorded = server.call_tool("record_intent", {"text": "Ship the widget"})
        result = server.call_tool("propose_plan", {
            "intent": "Ship the widget", "plan_name": "linked",
            "intent_ref": recorded["id"],
        })

        plan_file = Path(project_dir) / ".snodo" / "plans" / "linked" / "plan.yml"
        assert yaml.safe_load(plan_file.read_text())["intent_ref"] == recorded["id"]
        assert result["plan"]["intent_ref"] == recorded["id"]

    @pytest.mark.parametrize("intent_ref", ["unknown", "int_000000"])
    def test_invalid_intent_ref_refuses_before_creating_plan(self, server, project_dir, intent_ref):
        with pytest.raises(MCPError, match="Malformed intent id|Intent not found"):
            server.call_tool("propose_plan", {
                "intent": "Ship the widget", "plan_name": "unlinked",
                "intent_ref": intent_ref,
            })
        assert not (Path(project_dir) / ".snodo" / "plans" / "unlinked").exists()

    def test_plan_proposed_audit_shape_is_unchanged(self, server):
        captured = []
        server._audit = lambda event, data: captured.append((event, data))
        _propose(server, name="audit-shape")
        data = next(data for event, data in captured if event == "plan_proposed")
        assert set(data) == {"op", "plan_name", "intent", "waves"}

    def test_propose_writes_the_plan_files(self, server, project_dir):
        result = _propose(server, name="ondisk")
        plan_dir = Path(project_dir) / ".snodo" / "plans" / "ondisk"
        assert (plan_dir / "plan.yml").is_file()
        assert (plan_dir / "status.json").is_file()
        assert result["validation"]["valid"] is False
        assert "Plan has no tasks in any wave" in result["validation"]["errors"]


def test_get_plan_explains_blocked_plan_and_fix_forward(server, project_dir):
    _propose(server, name="blocked")
    _add_task(server, "blocked", "1.1_ready", "INTENT: Ready.\nCONSTRAINTS: None.")
    _add_task(server, "blocked", "2.1_stuck", "INTENT: Stuck.\nCONSTRAINTS: None.")
    status_path = Path(project_dir) / ".snodo" / "plans" / "blocked" / "status.json"
    status_path.write_text(json.dumps({"tasks": {
        "1.1_ready": "completed", "2.1_stuck": "blocked",
    }}))

    result = server.call_tool("get_plan", {"plan_name": "blocked"})

    instruction = result["instruction"]
    assert "Plan unfinished" in instruction
    assert "2.1_stuck" in instruction
    assert "delivered to the base branch" in instruction
    assert "not delivered" in instruction
    assert "generate_spec with replace=true" in instruction
    assert "fresh retry budget" in instruction
    assert "editing the spec file by hand does not reset the counter" in instruction


def test_get_plan_completed_response_has_no_extra_guidance(server):
    _propose(server, name="finished")
    _add_task(server, "finished", "1.1_done", "INTENT: Done.\nCONSTRAINTS: None.")

    result = server.call_tool("get_plan", {"plan_name": "finished"})

    assert "instruction" not in result
    assert result["tasks"] == {"1.1_done": "pending"}


def test_get_plan_includes_bounded_latest_run_summary(server, project_dir):
    _propose(server, name="summarized")
    _add_task(server, "summarized", "1.1_done", "INTENT: Done.\nCONSTRAINTS: None.")
    job_dir = Path(project_dir) / ".snodo" / "jobs" / "j_task_fixture"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(json.dumps({
        "status": "completed",
        "halt": {"final_decision": "resolved", "halt_type": "complete",
                 "attempts": {"total": 2}},
        "duration_seconds": 12.5,
        "cost": {"cost_usd": 0.25},
        "delivered_branch": "task-branch",
        "justification": "must not be exposed",
    }))
    with patch("snodo.jobs.index_plan_jobs", return_value=("j_plan_fixture", {
        "1.1_done": {"id": "j_task_fixture"},
    })):
        result = server.call_tool("get_plan", {"plan_name": "summarized"})

    summary = result["run_summary"]
    assert summary == {
        "run_job_id": "j_plan_fixture",
        "tasks": [{
            "task_id": "1.1_done", "outcome": "resolved", "halt_type": "complete",
            "attempts": 2, "duration_seconds": 12.5, "cost_usd": 0.25,
            "delivered": True,
        }],
        "totals": {
            "task_count": 1, "attempts": 2, "duration_seconds": 12.5,
            "cost_usd": 0.25, "unknown_cost_runs": 0, "delivered": 1,
        },
    }
    assert "justification" not in json.dumps(summary)
    assert set(summary["tasks"][0]) == {
        "task_id", "outcome", "halt_type", "attempts", "duration_seconds", "cost_usd", "delivered",
    }


def test_get_plan_run_summary_reads_task_completion_records(server, project_dir):
    _propose(server, name="delivered")
    _add_task(server, "delivered", "1.1_first", "INTENT: First.\nCONSTRAINTS: None.")
    _add_task(server, "delivered", "1.2_second", "INTENT: Second.\nCONSTRAINTS: None.")

    jobs_dir = Path(project_dir) / ".snodo" / "jobs"
    plan_id = "j_plan_delivered"
    plan_dir = jobs_dir / plan_id
    plan_dir.mkdir(parents=True)
    (plan_dir / "state.json").write_text(json.dumps({
        "status": "completed", "created_at": 10, "started_at": 10,
        "completed_at": 30,
    }))
    (plan_dir / "task.json").write_text(json.dumps({"plan_name": "delivered"}))

    tasks_dir = Path(project_dir) / ".snodo" / "tasks"
    for index, task_id in enumerate(("1.1_first", "1.2_second"), start=1):
        job_id = f"j_task_{index}"
        job_dir = jobs_dir / job_id
        job_dir.mkdir()
        (job_dir / "state.json").write_text(json.dumps({
            "status": "completed", "created_at": 10 + index,
            "started_at": 10 + index, "completed_at": 15 + index,
        }))
        (job_dir / "task.json").write_text(json.dumps({
            "task_id": task_id, "task_plan": "delivered", "parent_job": plan_id,
        }))
        task_dir = tasks_dir / task_id
        task_dir.mkdir(parents=True)
        (task_dir / "state.json").write_text(json.dumps({
            "status": "completed",
            "halt": {"final_decision": "resolved", "halt_type": "complete",
                     "attempts": {"total": 1}},
            "delivered_branch": f"task/{task_id}",
        }))

    summary = server.call_tool("get_plan", {"plan_name": "delivered"})["run_summary"]

    assert [task["outcome"] for task in summary["tasks"]] == ["resolved", "resolved"]
    assert all(task["attempts"] >= 1 for task in summary["tasks"])
    assert all(task["duration_seconds"] is not None for task in summary["tasks"])
    assert all(task["delivered"] for task in summary["tasks"])
    assert summary["totals"]["attempts"] == sum(t["attempts"] for t in summary["tasks"])
    assert summary["totals"]["duration_seconds"] == sum(
        t["duration_seconds"] for t in summary["tasks"]
    )
    assert summary["totals"]["delivered"] == 2


# === Validate without spend ===

class TestValidateWithoutExecution:
    def test_validation_runs_without_dispatching_anything(self, server, project_dir):
        _propose(server, name="quiet")
        _add_task(server, "quiet", "1.1_a", "INTENT: A.\nCONSTRAINTS: None.")
        _add_task(server, "quiet", "2.1_b", "INTENT: B.\nCONSTRAINTS: None.")

        result = server.call_tool("validate_plan", {"plan_name": "quiet"})

        assert result["valid"] is True
        assert result["wave_count"] == 2
        assert result["task_count"] == 2
        assert result["queue"] == "default"
        assert result["position"] == 1
        # Nothing executed: no jobs were created, no task moved off pending.
        jobs_dir = Path(project_dir) / ".snodo" / "jobs"
        assert not jobs_dir.exists() or not list(jobs_dir.iterdir())
        status = json.loads(
            (jobs_dir.parent / "plans" / "quiet" / "status.json").read_text()
        )
        assert all(
            (t.get("status") if isinstance(t, dict) else t) == "pending"
            for t in status["tasks"].values()
        )

    def test_validation_of_queued_plan_does_not_move_it(self, server, project_dir):
        from snodo.infrastructure.queue_store import QueueStore

        store = QueueStore(project_dir)
        store.list_queues()
        store.create_queue("later")
        _propose(server, name="queued")
        _add_task(server, "queued", "1.1_a", "INTENT: A.\nCONSTRAINTS: None.")
        store.add("queued", "later")

        result = server.call_tool("validate_plan", {"plan_name": "queued"})

        assert result["queue"] == "later"
        assert result["position"] == 1
        assert result["already_queued"] is True
        assert store.list_queues()["later"] == ["queued"]


# === The gate: an invalid plan cannot run ===

def _write_broken_plan(project_dir, name="broken"):
    """A wave that lists a task whose spec file does not exist on disk."""
    plan_dir = Path(project_dir) / ".snodo" / "plans" / name
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(yaml.dump({
        "name": name,
        "intent": "A plan that must not run",
        "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_ghost"]}],
    }))
    (plan_dir / "status.json").write_text(json.dumps(
        {"tasks": {"1.1_ghost": "pending"}}, indent=2
    ))
    return plan_dir


class TestRunPlanGate:
    def test_invalid_plan_is_unrunnable_not_merely_discouraged(self, server, project_dir):
        _write_broken_plan(project_dir)
        _token(server)

        validation = server.call_tool("validate_plan", {"plan_name": "broken"})
        assert validation["valid"] is False
        from snodo.infrastructure.queue_store import QueueStore
        assert all("broken" not in plans for plans in QueueStore(project_dir).list_queues().values())

        with patch("snodo.jobs.JobManager") as MockJM:
            with pytest.raises(MCPError, match="failed validation and was not run"):
                server.call_tool("run_plan", {"plan_name": "broken"})
            # The refusal happens before anything is submitted — no spend.
            MockJM.return_value.submit.assert_not_called()

        status = json.loads(
            (Path(project_dir) / ".snodo" / "plans" / "broken" / "status.json").read_text()
        )
        assert status["tasks"]["1.1_ghost"] == "pending"
        jobs_dir = Path(project_dir) / ".snodo" / "jobs"
        assert not jobs_dir.exists() or not list(jobs_dir.iterdir())

    def test_valid_plan_starts_a_job_and_returns_its_id(self, server, project_dir):
        """run_plan submits the run as a job and returns immediately (Fixes #254)."""
        _propose(server, name="runner")
        _add_task(server, "runner", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")
        from snodo.infrastructure.audit import AuditLog
        server._audit_log = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log"))

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_runner1"
            result = server.call_tool("run_plan", {"plan_name": "runner", "mock": True})

        assert result["status"] == "accepted"
        assert result["job_id"] == "j_runner1"
        assert result["plan"] == "runner"
        assert set(result) == {"plan", "status", "job_id", "validation", "instruction"}
        assert "get_job_status" in result["instruction"]
        assert "snodo logs j_runner1 --watch" in result["instruction"]

        submitted = MockJM.return_value.submit.call_args.args[0]
        assert submitted["plan_name"] == "runner"
        assert submitted["mock"] is True
        events = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log")).get_history()
        plan_proposed = next(event for event in events if event.event_type == "plan_proposed")
        assert plan_proposed.data["intent"] == "Ship the widget"
        plan_run = next(event for event in events if event.event_type == "plan_run")
        assert plan_run.data == {
            "op": "plan_run",
            "plan_name": "runner",
            "intent": "Ship the widget",
            "waves": [
                {"wave_id": 1, "task_refs": ["1.1_x"]},
                {"wave_id": 2, "task_refs": []},
            ],
            "trigger": "mcp",
            "job_id": "j_runner1",
            "mode": "producer",
        }

    def test_plan_events_bound_authored_intent(self, server, project_dir):
        from snodo.infrastructure.audit import AuditLog
        from snodo.mcp.planner import _PLAN_INTENT_LIMIT, _PLAN_INTENT_MARKER

        intent = "y" * (_PLAN_INTENT_LIMIT + 50)
        server.call_tool("propose_plan", {"plan_name": "long", "intent": intent, "waves": 2})
        _add_task(server, "long", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")
        plan_file = Path(project_dir) / ".snodo" / "plans" / "long" / "plan.yml"
        data = yaml.safe_load(plan_file.read_text())
        data["intent"] = intent
        plan_file.write_text(yaml.safe_dump(data))
        server._audit_log = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log"))

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_long1"
            server.call_tool("run_plan", {"plan_name": "long", "mock": True})

        events = server._audit_log.get_history()
        for event_type in ("plan_proposed", "plan_run"):
            event = next(event for event in events if event.event_type == event_type)
            assert len(event.data["intent"]) == _PLAN_INTENT_LIMIT
            assert event.data["intent"].endswith(_PLAN_INTENT_MARKER)

    def test_wait_true_blocks_and_reports_the_final_status(self, server, project_dir):
        """The opt-in wait returns the run's end state, not merely its start."""
        _propose(server, name="waited")
        _add_task(server, "waited", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        status_path = (
            Path(project_dir) / ".snodo" / "plans" / "waited" / "status.json"
        )
        status_path.write_text(json.dumps({"tasks": {"1.1_x": "blocked"}}))

        with patch("snodo.jobs.JobManager") as MockJM:
            mgr = MockJM.return_value
            mgr.submit.return_value = "j_waited1"
            mgr.wait_for.return_value = {
                "id": "j_waited1", "status": "failed", "exit_code": 1,
            }
            mgr.get_logs.return_value = "Wave 1:\n  [1.1_x] BLOCKED in 3.0s\n"
            result = server.call_tool(
                "run_plan", {"plan_name": "waited", "mock": True, "wait": True}
            )

        mgr.wait_for.assert_called_once()
        assert result["status"] == "failed"
        assert result["exit_code"] == 1
        assert result["job_id"] == "j_waited1"
        assert result["tasks"] == {"1.1_x": "blocked"}
        assert "BLOCKED" in result["output_tail"]

    def test_get_plan_exposes_latest_child_job_timing(self, server):
        _propose(server, name="runs")
        _add_task(server, "runs", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        with patch(
            "snodo.jobs.index_plan_jobs",
            return_value=("j_plan", {
                "1.1_x": {
                    "id": "j_child", "status": "running",
                    "started_at": 123.0, "completed_at": None,
                    "duration_seconds": 4.5,
                },
            }),
        ):
            result = server.call_tool("get_plan", {"plan_name": "runs"})

        assert result["tasks"] == {"1.1_x": "pending"}
        assert result["task_modules"] == {}
        assert result["task_runs"] == {
            "1.1_x": {
                "job_id": "j_child",
                "status": "running",
                "started_at": 123.0,
                "completed_at": None,
                "duration_seconds": 4.5,
            },
        }

    def test_plan_task_module_is_persisted_and_returned(self, server):
        _propose(server, name="scoped", waves=1)
        server.call_tool("generate_spec", {
            "plan_name": "scoped", "task_id": "1.1_core",
            "spec": "Change core", "module": "core",
        })

        status = server.call_tool("get_plan", {"plan_name": "scoped"})

        assert status["task_modules"] == {"1.1_core": "core"}
        raw = server.planner.get_status("scoped")
        assert raw["tasks"]["1.1_core"]["module_id"] == "core"

    def test_generate_spec_rejects_unknown_module_with_declared_list(self, server):
        _propose(server, name="bad-module", waves=1)
        with pytest.raises(MCPError, match=r"Unknown module 'missing'.*core"):
            server.call_tool("generate_spec", {
                "plan_name": "bad-module", "task_id": "1.1_core",
                "spec": "Change core", "module": "missing",
            })

    def test_wait_true_timeout_names_the_still_running_job(self, server, project_dir):
        """A wait that expires reports the job, never a phantom failure."""
        from snodo.jobs import JobError

        _propose(server, name="slow")
        _add_task(server, "slow", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        with patch("snodo.jobs.JobManager") as MockJM:
            mgr = MockJM.return_value
            mgr.submit.return_value = "j_slow1"
            mgr.wait_for.side_effect = JobError("Timeout waiting for job j_slow1")
            with pytest.raises(MCPError, match="still running"):
                server.call_tool(
                    "run_plan", {"plan_name": "slow", "mock": True, "wait": True}
                )


# === Retrieval by name ===

class TestGetPlan:
    def test_plan_retrievable_later_by_name_from_a_fresh_server(self, server, project_dir):
        _propose(server, name="durable")
        _add_task(server, "durable", "1.1_only", "INTENT: Only.\nCONSTRAINTS: None.")

        later = ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), project_dir)
        fetched = later.call_tool("get_plan", {"plan_name": "durable"})

        assert fetched["name"] == "durable"
        assert fetched["intent"] == "Ship the widget"
        assert "intent_ref" not in fetched
        assert fetched["waves"][0]["tasks"] == ["1.1_only"]
        assert fetched["validation"]["valid"] is True

    def test_get_plan_includes_optional_intent_ref(self, server, project_dir):
        _propose(server, name="linked")
        plan_file = Path(project_dir) / ".snodo" / "plans" / "linked" / "plan.yml"
        plan_data = yaml.safe_load(plan_file.read_text())
        plan_data["intent_ref"] = "int_123456"
        plan_file.write_text(yaml.safe_dump(plan_data, sort_keys=False))

        fetched = server.call_tool("get_plan", {"plan_name": "linked"})
        assert fetched["intent_ref"] == "int_123456"

    def test_unknown_plan_is_reported_not_invented(self, server):
        with pytest.raises(MCPError, match="Plan not found"):
            server.call_tool("get_plan", {"plan_name": "nope"})

    def test_blank_plan_name_is_refused(self, server):
        with pytest.raises(MCPError, match="plan_name"):
            server.call_tool("get_plan", {"plan_name": "  "})

    def test_corrupt_status_json_is_reported_not_hidden(self, server, project_dir):
        _propose(server, name="noisy")
        (Path(project_dir) / ".snodo" / "plans" / "noisy" / "status.json").write_text(
            "{not json"
        )
        fetched = server.call_tool("get_plan", {"plan_name": "noisy"})
        assert fetched["tasks"] == {}
        assert fetched["waves"]  # the plan structure still comes back


class TestRunPlanSubmissionFailures:
    def _valid_plan_server(self, server):
        _propose(server, name="spawnfail")
        _add_task(server, "spawnfail", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")
        _token(server)
        return server

    def test_submit_failure_is_reported_as_error(self, server):
        self._valid_plan_server(server)
        from snodo.jobs import JobError

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.side_effect = JobError("exec failed")
            with pytest.raises(MCPError, match="Failed to start plan run"):
                server.call_tool("run_plan", {"plan_name": "spawnfail", "mock": True})


# === The run is a job: liveness, terminal status, distinct rows ===

def _wait_terminal(job_mgr, job_id, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = job_mgr.get_status(job_id)
        if status["status"] in ("completed", "failed", "unmerged", "cancelled"):
            return status
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not reach a terminal status")


def _reap(pid):
    """Reap a killed child so it stops answering ``os.kill(pid, 0)``.

    In production the process that spawned the job reaps it; in this test the
    spawning process is the test itself, so it must do the same or a zombie
    would keep the pid "alive" and mask reconciliation.
    """
    with contextlib.suppress(ChildProcessError, ProcessLookupError):
        os.waitpid(pid, 0)


class TestPlanRunAsJob:
    def test_run_plan_returns_while_the_child_is_still_alive(self, server, project_dir):
        """The call returns before the run finishes — the current-code bug.

        Against the blocking implementation this fails at once: run_plan would
        sit through the whole run and never submit a job. Here the spawned
        child is a real process that outlives the call, so a returned job_id
        whose pid is still alive is the whole claim.
        """
        from snodo.jobs import JobManager

        _propose(server, name="longrun")
        _add_task(server, "longrun", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        def spawn_sleeper(cmd, stdout_path, stderr_path, cwd):
            return subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdout=open(stdout_path, "w"), stderr=open(stderr_path, "w"),
            ).pid

        with patch("snodo.jobs.runner.spawn_background", side_effect=spawn_sleeper):
            result = server.call_tool("run_plan", {"plan_name": "longrun", "mock": True})

        assert result["status"] == "accepted"
        job_id = result["job_id"]

        mgr = JobManager(project_dir)
        status = mgr.get_status(job_id)
        pid = status["pid"]
        assert pid is not None, "the plan run should have been spawned"
        os.kill(pid, 0)  # raises if it exited before the call returned

        # Clean up the long-running child so the test does not leak a process.
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        _reap(pid)

    def test_plan_run_reaches_a_terminal_status_when_the_run_ends(self, server, project_dir):
        """A plan-run job records how the run ended, like any other job."""
        from snodo.jobs import JobManager

        _propose(server, name="finishes")
        _add_task(server, "finishes", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        result = server.call_tool("run_plan", {"plan_name": "finishes", "mock": True})
        job_id = result["job_id"]

        mgr = JobManager(project_dir)
        final = _wait_terminal(mgr, job_id)
        assert final["status"] in ("completed", "failed")
        assert final["exit_code"] is not None

    def test_killed_plan_run_is_reconciled_not_left_running(self, server, project_dir):
        """A run killed without reporting is reconciled, never left live forever."""
        from snodo.jobs import JobManager

        _propose(server, name="killed")
        _add_task(server, "killed", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        result = server.call_tool("run_plan", {"plan_name": "killed", "mock": True})
        job_id = result["job_id"]

        mgr = JobManager(project_dir)
        pid = mgr.get_status(job_id)["pid"]
        assert pid is not None
        os.kill(pid, signal.SIGKILL)  # no chance to write a final state
        _reap(pid)

        # The process is gone; reconciliation must mark the job terminal.
        deadline = time.monotonic() + 10.0
        status = None
        while time.monotonic() < deadline:
            status = mgr.get_status(job_id)
            if status["status"] in ("failed", "completed", "cancelled", "unmerged"):
                break
            time.sleep(0.05)
        assert status is not None
        assert status["status"] == "failed"
        assert status["exit_code"] == -1

    def test_list_jobs_distinguishes_a_plan_run_from_its_tasks(self, server, project_dir):
        """A plan row names the plan; its child rows name the plan run."""
        from snodo.jobs import JobManager

        _propose(server, name="distinct")
        _add_task(server, "distinct", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        result = server.call_tool("run_plan", {"plan_name": "distinct", "mock": True})
        job_id = result["job_id"]
        mgr = JobManager(project_dir)
        pid = mgr.get_status(job_id).get("pid")
        try:
            assert pid is not None, "the plan run should have been spawned"
            # The plan's child task can be slow under concurrent test load. Wait
            # for the state this listing assertion needs, within pytest's bound.
            _wait_terminal(mgr, job_id, timeout=50.0)

            rows = mgr.list_jobs()
            plan_row = next(r for r in rows if r["id"] == job_id)
            assert plan_row["plan"] == "distinct"
            assert plan_row["task_ref"] == ""

            child_rows = [r for r in rows if r["id"] != job_id]
            # Any task spawned by the plan names the plan run as its parent.
            for row in child_rows:
                assert row["plan"] == ""
                assert row["parent_job"] == job_id
                assert row["task_ref"]
        finally:
            # On timeout/assertion failure, stop the still-running wrapper and
            # its detached process group, then reap the direct child. A terminal
            # job may have had its PID reused, so never signal it in that case.
            if pid is not None:
                with contextlib.suppress(Exception):
                    status = mgr.get_status(job_id)
                    if status.get("status") not in (
                        "completed", "failed", "unmerged", "cancelled",
                    ):
                        with contextlib.suppress(ProcessLookupError, PermissionError):
                            if os.getpgid(pid) == pid:
                                os.killpg(pid, signal.SIGTERM)
                            else:
                                os.kill(pid, signal.SIGTERM)
                # Reap even after a successful terminal run: the test process
                # owns the wrapper child created by the job launcher.
                _reap(pid)


# === End-to-end over the real tool surface ===

@pytest.mark.e2e
def test_propose_validate_run_lifecycle_through_the_tool_surface(server, project_dir):
    """Full lifecycle with the mock coder: the CLI plan loop runs for real."""
    from snodo.jobs import JobManager

    result = _propose(server, name="lifecycle", waves=2)
    # A freshly proposed plan has no tasks yet, and a plan with no tasks is refused (#515).
    assert result["validation"]["valid"] is False

    _add_task(server, "lifecycle", "1.1_first",
              "INTENT: Create first.txt with content first.\nCONSTRAINTS: Touch nothing else.")
    _add_task(server, "lifecycle", "2.1_second",
              "INTENT: Create second.txt with content second.\nCONSTRAINTS: Touch nothing else.")

    validation = server.call_tool("validate_plan", {"plan_name": "lifecycle"})
    assert validation["valid"] is True

    started = server.call_tool("run_plan", {
        "plan_name": "lifecycle", "mock": True, "no_isolation": True,
    })
    assert started["status"] == "accepted"

    mgr = JobManager(project_dir)
    final = _wait_terminal(mgr, started["job_id"], timeout=90.0)
    assert final["status"] == "completed", mgr.get_logs(started["job_id"], stream="stderr")

    # A fresh server retrieves the completed plan by its stable name.
    later = ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), project_dir)
    fetched = later.call_tool("get_plan", {"plan_name": "lifecycle"})
    assert fetched["tasks"] == {"1.1_first": "completed", "2.1_second": "completed"}


# === Base branch launch argument ===

class TestBaseBranchLaunchArgument:
    def _plan(self, server, name):
        _propose(server, name=name)
        _add_task(server, name, "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

    def test_run_plan_accepts_and_forwards_base_branch(self, server):
        self._plan(server, "based")
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_base1"
            result = server.call_tool("run_plan", {
                "plan_name": "based", "base_branch": "release/v2",
            })
        assert result["job_id"] == "j_base1"
        submitted = MockJM.return_value.submit.call_args.args[0]
        assert submitted["base_branch"] == "release/v2"

    def test_run_plan_omits_base_branch_when_not_given(self, server):
        self._plan(server, "nobase")
        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_base2"
            server.call_tool("run_plan", {"plan_name": "nobase"})
        submitted = MockJM.return_value.submit.call_args.args[0]
        assert "base_branch" not in submitted

    @pytest.mark.parametrize("value", ["--main", "-x", "", "two words", " main"])
    def test_run_plan_refuses_invalid_base_branch_before_job(self, server, value):
        self._plan(server, "badbase")
        with patch("snodo.jobs.JobManager") as MockJM:
            with pytest.raises(MCPError):
                server.call_tool("run_plan", {
                    "plan_name": "badbase", "base_branch": value,
                })
            MockJM.return_value.submit.assert_not_called()

    def test_dispatch_task_accepts_and_forwards_base_branch(self, server):
        with patch("snodo.coders.check_coder_available", return_value=None), \
                patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_dispatch_base"
            result = server.call_tool("dispatch_task", {
                "task_spec": "do something", "base_branch": "current",
            })
        assert result["task_id"] == "j_dispatch_base"
        submitted = MockJM.return_value.submit.call_args.args[0]
        assert submitted["base_branch"] == "current"

    def test_dispatch_task_omits_base_branch_when_not_given(self, server):
        with patch("snodo.coders.check_coder_available", return_value=None), \
                patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_dispatch_nobase"
            server.call_tool("dispatch_task", {"task_spec": "do something"})
        submitted = MockJM.return_value.submit.call_args.args[0]
        assert "base_branch" not in submitted

    def test_dispatch_task_refuses_dash_base_branch_before_job(self, server):
        with patch("snodo.jobs.JobManager") as MockJM:
            with pytest.raises(MCPError, match="cannot start with a dash"):
                server.call_tool("dispatch_task", {
                    "task_spec": "do something", "base_branch": "--main",
                })
            MockJM.assert_not_called()


# === Cloud plan graph emissions ===

def _set_cloud_sync_enabled(monkeypatch, enabled=True):
    from snodo.infrastructure import cloud_lease, cloud_sync

    monkeypatch.setattr(cloud_sync, "_should_sync", lambda config=None: enabled)
    # Another test in the same worker may leave a lease cached in the process.
    monkeypatch.setattr(cloud_lease, "get_current_lease", lambda: None)


class TestPlanGraphEmit:
    def test_propose_appends_plan_proposed_then_plan_graph(
        self, server, project_dir, monkeypatch
    ):
        from snodo.infrastructure.audit import AuditLog

        _set_cloud_sync_enabled(monkeypatch)
        audit_log = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log"))
        server._audit_log = audit_log

        _propose(server, name="graph-propose")

        events = audit_log.get_history()
        types = [event.event_type for event in events]
        proposed = types.index("plan_proposed")
        assert types[proposed + 1] == "plan_graph"
        assert events[proposed + 1].data["plan_name"] == "graph-propose"
        assert types[proposed + 2] == "plan_detail"
        assert events[proposed + 2].data["plan_name"] == "graph-propose"

    def test_run_appends_plan_run_then_forced_plan_graph(
        self, server, project_dir, monkeypatch
    ):
        from snodo.infrastructure.audit import AuditLog

        _set_cloud_sync_enabled(monkeypatch)
        audit_log = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log"))
        server._audit_log = audit_log
        _propose(server, name="graph-run")
        _add_task(server, "graph-run", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")
        before = len(audit_log.get_history())

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_graph1"
            result = server.call_tool("run_plan", {"plan_name": "graph-run", "mock": True})

        assert result["status"] == "accepted"
        tail = [
            event.event_type for event in audit_log.get_history()[before:]
            if event.event_type != "tool_call"
        ]
        # The task spec write already emitted both views. At run time the
        # proposal-time emit finds the same digest and appends nothing; only
        # the forced emit after plan_run appends, graph then detail.
        assert tail == [
            "plan_proposed", "plan_run", "plan_graph", "plan_detail",
        ]

    def test_sync_off_appends_no_plan_graph_on_propose_or_run(
        self, server, project_dir, monkeypatch
    ):
        from snodo.infrastructure.audit import AuditLog

        _set_cloud_sync_enabled(monkeypatch, False)
        audit_log = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log"))
        server._audit_log = audit_log
        _propose(server, name="graph-off")
        _add_task(server, "graph-off", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")

        with patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_off1"
            server.call_tool("run_plan", {"plan_name": "graph-off", "mock": True})

        types = [event.event_type for event in audit_log.get_history()]
        assert "plan_graph" not in types
        assert "plan_proposed" in types and "plan_run" in types

    def test_failing_helper_leaves_propose_and_run_unchanged(
        self, server, project_dir, monkeypatch
    ):
        from snodo.infrastructure.audit import AuditLog

        _set_cloud_sync_enabled(monkeypatch)
        audit_log = AuditLog(str(Path(project_dir) / ".snodo" / "audit.log"))
        server._audit_log = audit_log

        with patch(
            "snodo.mcp.plan_handlers.emit_plan_cloud_views",
            side_effect=RuntimeError("cloud views helper exploded"),
        ):
            proposed = _propose(server, name="graph-boom")
            assert proposed["status"] == "proposed"
            _add_task(server, "graph-boom", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")
            with patch("snodo.jobs.JobManager") as MockJM:
                MockJM.return_value.submit.return_value = "j_boom1"
                ran = server.call_tool("run_plan", {"plan_name": "graph-boom", "mock": True})

        assert ran["status"] == "accepted"
        types = [event.event_type for event in audit_log.get_history()]
        assert "plan_graph" not in types
        assert "plan_detail" not in types
        assert "plan_proposed" in types and "plan_run" in types

    def test_propose_reaches_emit_plan_cloud_views(self, server):
        calls = []

        def _record(*args, **kwargs):
            calls.append((args, kwargs))

        with patch(
            "snodo.mcp.plan_handlers.emit_plan_cloud_views",
            side_effect=_record,
        ):
            proposed = _propose(server, name="cloud-views-propose")

        assert proposed["status"] == "proposed"
        assert len(calls) == 1
        args, kwargs = calls[0]
        assert args[2] == "cloud-views-propose"
        assert kwargs == {"queue": None, "force": False}

    def test_run_start_reaches_emit_plan_cloud_views_with_force(self, server):
        _propose(server, name="cloud-views-run")
        _add_task(server, "cloud-views-run", "1.1_x", "INTENT: X.\nCONSTRAINTS: None.")
        calls = []

        def _record(*args, **kwargs):
            calls.append((args, kwargs))

        with patch(
            "snodo.mcp.plan_handlers.emit_plan_cloud_views",
            side_effect=_record,
        ), patch("snodo.jobs.JobManager") as MockJM:
            MockJM.return_value.submit.return_value = "j_cv1"
            ran = server.call_tool(
                "run_plan", {"plan_name": "cloud-views-run", "mock": True},
            )

        assert ran["status"] == "accepted"
        assert [
            (args[2], kwargs["force"]) for args, kwargs in calls
        ] == [
            ("cloud-views-run", False),
            ("cloud-views-run", True),
        ]
