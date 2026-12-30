"""Fresh retries of plan tickets are refused with the path that restarts them."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from snodo.compiler.models import Protocol
from snodo.mcp.server import MCPError, ProtocolMCPServer
from snodo.mcp.tools import TOOL_REGISTRY

PROTOCOL_DATA = {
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
    "validators": [{"validator_id": "security", "validator_type": "security"}],
    "disagreement_policy": "unanimous",
    "initial_mode": "full",
}


@pytest.fixture
def project_dir():
    root = tempfile.mkdtemp()
    subprocess.run(["git", "init"], cwd=root, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=root, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=root, capture_output=True, check=True,
    )
    (Path(root) / "README.md").write_text("test")
    subprocess.run(["git", "add", "."], cwd=root, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=root, capture_output=True, check=True
    )
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def server(project_dir):
    return ProtocolMCPServer(Protocol(**PROTOCOL_DATA), project_dir)


def test_fresh_retry_of_plan_ticket_is_refused_with_plan_and_ticket(server, tmp_path):
    job_dir = tmp_path / "j-plan-child"
    job_dir.mkdir()
    lineage = {
        "task_plan": "release",
        "task_wave": 1,
        "parent_job": "j-plan",
        "base": "snodo/plan/release/j-plan",
    }
    (job_dir / "task.json").write_text(
        json.dumps({"task_id": "1.2_short_spec", "description": "task spec", **lineage})
    )
    from unittest.mock import patch

    with patch("snodo.jobs.JobManager") as MockJM:
        MockJM.return_value._job_dir.return_value = job_dir
        with pytest.raises(MCPError) as exc_info:
            server._handle_retry_job({"job_id": "j-plan-child", "fresh_start": True})
        MockJM.return_value.submit.assert_not_called()

    message = str(exc_info.value)
    assert "release" in message
    assert "1.2_short_spec" in message
    assert "a fresh attempt would not count for the plan" in message
    assert "generate_spec" in message
    assert "replace=true" in message
    assert "run_plan" in message
    assert "queue_run" in message


def test_fresh_retry_of_job_without_a_plan_still_starts(server, tmp_path):
    from unittest.mock import patch

    job_dir = tmp_path / "j-plain"
    job_dir.mkdir()
    (job_dir / "task.json").write_text(
        json.dumps({"task_id": "plain-task", "description": "plain spec"})
    )
    captured = {}
    with patch("snodo.jobs.JobManager") as MockJM:
        MockJM.return_value._job_dir.return_value = job_dir
        MockJM.return_value.submit.side_effect = lambda args: (
            captured.update(args) or "j-plain-fresh"
        )
        result = server._handle_retry_job({"job_id": "j-plain", "fresh_start": True})

    assert result["status"] == "accepted"
    assert result["job_id"] == "j-plain-fresh"
    assert result["worktree_action"] == "fresh_from_main"
    assert captured["task_id"].startswith("plain-task_fresh_")
    assert captured["retry_task_id"] is None


def test_usual_retry_of_plan_ticket_still_starts(server, tmp_path):
    from unittest.mock import patch

    job_dir = tmp_path / "j-plan-child"
    job_dir.mkdir()
    lineage = {
        "task_plan": "release",
        "task_wave": 1,
        "parent_job": "j-plan",
        "base": "snodo/plan/release/j-plan",
    }
    (job_dir / "task.json").write_text(
        json.dumps({"task_id": "1.2_short_spec", "description": "task spec", **lineage})
    )
    captured = {}
    with patch("snodo.jobs.JobManager") as MockJM, patch(
        "snodo.jobs.index_plan_jobs", return_value=("j-plan", {})
    ), patch("git.Repo") as Repo:
        Repo.return_value.references = [type("Ref", (), {"name": lineage["base"]})()]
        MockJM.return_value._job_dir.return_value = job_dir
        MockJM.return_value.submit.side_effect = lambda args: (
            captured.update(args) or "j-plan-retry"
        )
        result = server._handle_retry_job({"job_id": "j-plan-child"})

    assert result["status"] == "accepted"
    assert result["job_id"] == "j-plan-retry"
    assert result["worktree_action"] == "continued_previous_attempt"
    assert {key: captured[key] for key in lineage} == lineage


def test_retry_description_explains_the_plan_refusal():
    description = TOOL_REGISTRY["retry_job"]["description"]
    assert "a fresh attempt would not count for the plan" in description
    assert "generate_spec with replace=true" in description
    assert "run_plan or queue_run" in description
