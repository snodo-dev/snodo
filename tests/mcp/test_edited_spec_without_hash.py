"""Warnings when a hand-written plan's ticket differs from its kept text.

These plans are written by hand: no ``generate_spec`` runs, so ``status.json``
carries a plain status such as ``"blocked"`` and no recorded ``spec_hash``.
The text a repeat uses is the one kept with the tried task in
``.snodo/tasks/<task_id>/state.json``.
"""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from snodo.compiler.models import Protocol
from snodo.mcp.server import ProtocolMCPServer


_PROTOCOL_DATA = {
    "protocol_id": "edited_spec_without_hash_test",
    "name": "Edited Spec Without Hash Test Protocol",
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

_PLAN = """name: handwritten
intent: Ship the widget
waves:
  - id: 1
    depends_on: []
    tasks:
      - "1.1_widget"
"""

_SPEC = "INTENT: Build the widget.\nCONSTRAINTS: Keep it small."
_EDITED = "INTENT: Build the widget differently.\nCONSTRAINTS: None."


@pytest.fixture
def server(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    return ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), str(tmp_path))


def _make_handwritten_plan(server, name="handwritten"):
    plan_dir = Path(server.planner.plans_dir) / name
    wave_dir = plan_dir / "wave_1"
    wave_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(_PLAN)
    (plan_dir / "status.json").write_text(json.dumps({"tasks": {}}))
    spec_file = wave_dir / "1.1_widget_task.md"
    spec_file.write_text(_SPEC)
    return plan_dir, spec_file


def _set_status(plan_dir, entry, task_id="1.1_widget"):
    (plan_dir / "status.json").write_text(
        json.dumps({"tasks": {task_id: entry}})
    )


def _write_task_state(server, data, task_id="1.1_widget"):
    task_dir = (
        Path(server.planner.project_root) / ".snodo" / "tasks" / task_id
    )
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "state.json").write_text(json.dumps(data))


def _write_kept_spec(server, text, task_id="1.1_widget"):
    _write_task_state(
        server,
        {"task_id": task_id, "description": text, "status": "blocked"},
        task_id=task_id,
    )


def _validate(server, name="handwritten"):
    return server.call_tool("validate_plan", {"plan_name": name})


def _run_plan(server, name="handwritten"):
    with patch("snodo.jobs.JobManager") as job_manager:
        job_manager.return_value.submit.return_value = "j_handwritten1"
        return server.call_tool("run_plan", {"plan_name": name, "mock": True})


def _widget_warnings(result):
    return [w for w in result["warnings"] if "1.1_widget" in w]


@pytest.mark.parametrize("entry", ["blocked", {"status": "blocked"}])
def test_handwritten_ticket_warns_in_both_answers_without_a_hash(server, entry):
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, entry)
    _write_kept_spec(server, _SPEC)
    spec_file.write_text(_EDITED)

    validation = _validate(server)
    assert validation["valid"] is True
    warnings = _widget_warnings(validation)
    assert len(warnings) == 1
    assert "earlier text" in warnings[0]
    assert "generate_spec with replace=true" in warnings[0]
    assert "new text count" in warnings[0]

    run = _run_plan(server)
    assert run["status"] == "accepted"
    assert run["job_id"] == "j_handwritten1"
    assert run["validation"]["valid"] is True
    assert run["validation"]["warnings"] == validation["warnings"]


def test_line_ends_and_outer_spaces_do_not_count_as_a_difference(server):
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, "blocked")
    _write_kept_spec(server, _SPEC)
    spec_file.write_bytes(
        (" \n" + _SPEC.replace("\n", "\r\n") + "  \r\n").encode()
    )

    validation = _validate(server)
    assert validation["valid"] is True
    assert not _widget_warnings(validation)

    run = _run_plan(server)
    assert run["status"] == "accepted"
    assert not _widget_warnings(run["validation"])


def test_pending_ticket_never_tried_has_no_warning(server):
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, "pending")
    _write_kept_spec(server, _SPEC)
    spec_file.write_text(_EDITED)

    validation = _validate(server)
    assert validation["valid"] is True
    assert not _widget_warnings(validation)


def test_completed_ticket_has_no_warning(server):
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, "completed")
    _write_kept_spec(server, _SPEC)
    spec_file.write_text(_EDITED)

    validation = _validate(server)
    assert validation["valid"] is True
    assert not _widget_warnings(validation)


def test_unreadable_kept_text_has_no_warning(server):
    # No task state at all: the kept text cannot be read.
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, "blocked")
    spec_file.write_text(_EDITED)

    validation = _validate(server)
    assert validation["valid"] is True
    assert not _widget_warnings(validation)


@pytest.mark.parametrize(
    "state_text",
    [
        "{not valid json",
        json.dumps({"task_id": "1.1_widget", "status": "blocked"}),
    ],
)
def test_corrupt_or_spec_less_task_state_has_no_warning(server, state_text):
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, "blocked")
    task_dir = (
        Path(server.planner.project_root) / ".snodo" / "tasks" / "1.1_widget"
    )
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(state_text)
    spec_file.write_text(_EDITED)

    validation = _validate(server)
    assert validation["valid"] is True
    assert not _widget_warnings(validation)


def test_same_kept_text_has_no_warning(server):
    plan_dir, spec_file = _make_handwritten_plan(server)
    _set_status(plan_dir, "blocked")
    _write_kept_spec(server, _SPEC)
    assert spec_file.read_text() == _SPEC

    validation = _validate(server)
    assert validation["valid"] is True
    assert not _widget_warnings(validation)
