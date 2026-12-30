"""Warnings when a tried task's spec file was edited outside generate_spec."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from snodo.compiler.models import Protocol
from snodo.mcp.server import ProtocolMCPServer


_PROTOCOL_DATA = {
    "protocol_id": "edited_specs_test",
    "name": "Edited Specs Test Protocol",
    "version": "1.0.0",
    "initial_mode": "producer",
    "modes": [
        {
            "mode_id": "producer",
            "name": "Producer",
            "tools": ["edit", "dispatch", "test", "plan"],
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
    "disagreement_policy": "unanimous",
}

_SPEC = "INTENT: Build the widget.\nCONSTRAINTS: Keep it small."


@pytest.fixture
def server(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    return ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), str(tmp_path))


def _make_plan(server, name="edited"):
    server.call_tool(
        "propose_plan",
        {"intent": "Ship the widget", "plan_name": name, "waves": 1},
    )
    server.call_tool(
        "generate_spec",
        {"plan_name": name, "task_id": "1.1_widget", "spec": _SPEC},
    )
    plan_dir = Path(server.planner.plans_dir) / name
    spec_file = plan_dir / "wave_1" / "1.1_widget_task.md"
    return plan_dir, spec_file


def _set_status(plan_dir, status, task_id="1.1_widget"):
    status_file = plan_dir / "status.json"
    data = json.loads(status_file.read_text())
    data["tasks"][task_id]["status"] = status
    status_file.write_text(json.dumps(data))


def _run_plan(server, name="edited"):
    with patch("snodo.jobs.JobManager") as job_manager:
        job_manager.return_value.submit.return_value = "j_edited1"
        return server.call_tool("run_plan", {"plan_name": name, "mock": True})


def test_blocked_task_with_hand_edited_file_warns_in_both_answers(server):
    plan_dir, spec_file = _make_plan(server)
    _set_status(plan_dir, "blocked")
    spec_file.write_text("INTENT: Build the widget differently.\nCONSTRAINTS: None.")

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    warnings = [w for w in validation["warnings"] if "1.1_widget" in w]
    assert len(warnings) == 1
    assert "earlier text" in warnings[0]
    assert "generate_spec with replace=true" in warnings[0]
    assert "new text count" in warnings[0]

    run = _run_plan(server)
    assert run["status"] == "accepted"
    assert run["validation"]["warnings"] == validation["warnings"]


def test_replacement_through_generate_spec_clears_warning(server):
    plan_dir, spec_file = _make_plan(server)
    _set_status(plan_dir, "blocked")
    edited = "INTENT: Build the widget differently.\nCONSTRAINTS: None."
    spec_file.write_text(edited)
    assert any(
        "1.1_widget" in warning
        for warning in server.call_tool("validate_plan", {"plan_name": "edited"})["warnings"]
    )

    server.call_tool(
        "generate_spec",
        {
            "plan_name": "edited",
            "task_id": "1.1_widget",
            "spec": edited,
            "replace": True,
        },
    )
    # Keep the task marked tried so absence is due to the updated hash.
    _set_status(plan_dir, "blocked")

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    assert not any("1.1_widget" in w for w in validation["warnings"])
    assert not any("1.1_widget" in w for w in _run_plan(server)["validation"]["warnings"])


def test_pending_task_with_edited_file_has_no_warning(server):
    plan_dir, spec_file = _make_plan(server)
    spec_file.write_text("INTENT: Edited before the first start.\nCONSTRAINTS: None.")

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    assert not any("1.1_widget" in w for w in validation["warnings"])


def test_completed_task_with_edited_file_has_no_warning(server):
    plan_dir, spec_file = _make_plan(server)
    _set_status(plan_dir, "completed")
    spec_file.write_text("INTENT: Edited after completion.\nCONSTRAINTS: None.")

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    assert not any("1.1_widget" in w for w in validation["warnings"])


def test_missing_spec_file_has_no_edited_spec_warning(server):
    plan_dir, spec_file = _make_plan(server)
    _set_status(plan_dir, "blocked")
    spec_file.unlink()

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert not any(
        "earlier text" in w and "1.1_widget" in w for w in validation["warnings"]
    )


def test_plan_without_recorded_hashes_has_no_warning(server):
    plan_dir, spec_file = _make_plan(server)
    status_file = plan_dir / "status.json"
    data = json.loads(status_file.read_text())
    data["tasks"]["1.1_widget"] = {"status": "blocked"}
    status_file.write_text(json.dumps(data))
    spec_file.write_text("INTENT: Edited with no recorded hash.\nCONSTRAINTS: None.")

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    assert not any("1.1_widget" in w for w in validation["warnings"])


def test_line_ending_only_edit_hashes_the_same_as_recorded(server):
    plan_dir, spec_file = _make_plan(server)
    _set_status(plan_dir, "blocked")
    spec_file.write_bytes(_SPEC.replace("\n", "\r\n").encode())

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    assert not any("1.1_widget" in w for w in validation["warnings"])


def test_warning_does_not_change_valid_or_stop_run(server):
    plan_dir, spec_file = _make_plan(server)
    _set_status(plan_dir, "blocked")
    spec_file.write_text("INTENT: Build the widget differently.\nCONSTRAINTS: None.")

    validation = server.call_tool("validate_plan", {"plan_name": "edited"})
    assert validation["valid"] is True
    assert validation["errors"] == []
    assert validation["warnings"]

    run = _run_plan(server)
    assert run["validation"]["valid"] is True
    assert run["job_id"] == "j_edited1"
