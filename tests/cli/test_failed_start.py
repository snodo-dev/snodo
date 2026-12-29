"""A task that cannot start records why, as an environment halt.

FILE: tests/cli/test_failed_start.py

Both pre-engine exits of ``_execute_task`` — a worktree that cannot be made
and a graph that cannot be built — write one ``halt`` event and the same halt
payload the engine writes, so the plan records the task ``errored``, the job
and session carry the reason, and the live view is updated. The original
printed error and exit code are unchanged, including when recording fails.
"""

import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from snodo.cli.commands.plan_run import _task_record_status
from snodo.cli.commands.run_cmd import _execute_task
from snodo.compiler.models import Mode, Protocol, Validator
from snodo.core.interfaces import Task
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.environment import EnvironmentPrepError
from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.worktree import WorktreeIsolationError


def _protocol():
    return Protocol(
        protocol_id="failed_start",
        name="Failed Start",
        version="1.0.0",
        initial_mode="producer",
        modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
        validators=[Validator(validator_id="v1", validator_type="security")],
    )


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    (root / ".snodo").mkdir(parents=True)
    for key in (
        "SNODO_BENCHMARK", "SNODO_PLAN_JOB", "SNODO_PROJECT_ROOT",
        "SNODO_WORKTREE_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SNODO_JOB_ID", "j_failed_start")
    job_dir = root / ".snodo" / "jobs" / "j_failed_start"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(json.dumps({"status": "running"}))
    audit_log = AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test")
    session_manager = SessionManager(
        audit_log=audit_log, sessions_dir=tmp_path / "sessions",
    )
    session = session_manager.create_session("producer", str(root))
    return SimpleNamespace(
        root=root, audit_log=audit_log, session_manager=session_manager,
        session=session, job_dir=job_dir,
    )


def _args(project, **overrides):
    args = SimpleNamespace(
        mock=True,
        verbose=False,
        audit_log=project.audit_log,
        session_manager=project.session_manager,
        resume=None,
        retain_worktree=False,
        no_isolation=False,
        plan=None,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


def _run_execute(project, task, args, *, graph=None, worktree=None):
    with patch("snodo.infrastructure.paths.require_project_root", return_value=str(project.root)), \
         patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(project.session, "producer")), \
         patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
         patch("snodo.cli.commands.run_cmd.attempt_workspace_facts",
               return_value=("task/branch", task.id)):
        if worktree is not None:
            with patch("snodo.infrastructure.worktree.setup_for_task", side_effect=worktree):
                return _execute_task(args, _protocol(), task, "gpt-4")
        with patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"):
            if graph is not None:
                with patch("snodo.engine.loop.build_protocol_graph", side_effect=graph), \
                     patch("snodo.infrastructure.worktree.remove_worktree") as remove:
                    result = _execute_task(args, _protocol(), task, "gpt-4")
                    return result, remove
            with patch("snodo.cli.commands.run_cmd._build_graph", return_value=None):
                return _execute_task(args, _protocol(), task, "gpt-4")


def _halt_event(project):
    events = project.audit_log.get_history("halt")
    assert len(events) == 1, [e.event_type for e in project.audit_log.get_history()]
    return events[0]


def _assert_halt_recorded(project, task, reason):
    event = _halt_event(project)
    data = event.data
    assert data["task_ref"] == task.id
    assert data["reason"] == reason
    assert data["halt_type"] == "environment_error"
    assert data["raw_halt_type"] == "environment_error"
    assert data["blocker_validators"] == []
    assert data["session_id"] == project.session.session_id
    assert data["job_id"] == "j_failed_start"
    assert "usage" in data
    assert data["plan_name"] == task.plan_name
    assert data["plan_wave"] == task.plan_wave

    job_state = json.loads((project.job_dir / "state.json").read_text())
    assert job_state["halt"]["final_decision"] == "environment_error"
    assert job_state["halt"]["halt_type"] == "environment_error"
    assert job_state["halt"]["reason"] == reason
    assert job_state["halt"]["task_id"] == task.id

    session = project.session_manager.load_session(project.session.session_id)
    halt = session.checkpoint.decisions["halt"][task.id]
    assert halt["final_decision"] == "environment_error"
    assert halt["halt_type"] == "environment_error"
    assert halt["reason"] == reason
    assert halt["task_id"] == task.id
    assert halt["task_spec"] == task.spec


def _with_live_order(project):
    order = []
    real_append = project.audit_log.append_event

    def tracking_append(event_type, data):
        order.append(("event", event_type))
        return real_append(event_type, data)

    def tracking_push(*args, **kwargs):
        order.append(("push", args, kwargs))
        return True

    return order, patch.object(
        project.audit_log, "append_event", side_effect=tracking_append,
    ), patch(
        "snodo.infrastructure.cloud_liveness.request_liveness_push",
        side_effect=tracking_push,
    )


def test_graph_failure_records_environment_halt_and_live_push(project, capsys):
    task = Task(
        id="task_1_1", spec="Spec for task 1.1",
        plan_name="failed_plan", plan_wave="1",
    )
    order, append_patch, push_patch = _with_live_order(project)
    with append_patch as append, push_patch as push:
        result, remove = _run_execute(
            project, task, _args(project), graph=RuntimeError("missing signing key"),
        )

    assert result == 1
    assert remove.called
    err = capsys.readouterr().err
    assert "Error: Failed to build graph: missing signing key" in err
    _assert_halt_recorded(project, task, "Failed to build graph: missing signing key")

    # The live push is requested after the halt event.
    halt_index = order.index(("event", "halt"))
    push_index = next(
        i for i, entry in enumerate(order) if entry[0] == "push"
    )
    assert halt_index < push_index
    push.assert_called_once()
    assert push.call_args.kwargs.get("force") is True
    assert append.call_count >= 1


@pytest.mark.parametrize(
    ("failure", "expected_reason", "existing_event"),
    [
        (
            WorktreeIsolationError("no commits in this repository"),
            "no commits in this repository",
            "worktree_isolation_failed",
        ),
        (
            EnvironmentPrepError("npm ci", 1, "lockfile out of date\nsecond line"),
            "Environment preparation failed (exit 1) running 'npm ci': lockfile out of date second line",
            "environment_prep_failed",
        ),
    ],
    ids=["worktree_isolation", "environment_prep"],
)
def test_worktree_failure_records_environment_halt(
    project, capsys, failure, expected_reason, existing_event,
):
    task = Task(
        id="task_2_1", spec="Spec for task 2.1",
        plan_name="failed_plan", plan_wave="2",
    )
    order, append_patch, push_patch = _with_live_order(project)
    with append_patch as append, push_patch as push:
        result = _run_execute(project, task, _args(project), worktree=failure)

    assert result == 1
    err = capsys.readouterr().err
    assert f"Error: {failure}" in err
    if not isinstance(failure, EnvironmentPrepError):
        assert "Task isolation is required by default" in err
    _assert_halt_recorded(project, task, expected_reason)

    # The existing setup event is still written, and still before the halt.
    event_types = [e.event_type for e in project.audit_log.get_history()]
    assert existing_event in event_types
    assert event_types.count("halt") == 1
    assert event_types.index(existing_event) < event_types.index("halt")

    halt_index = order.index(("event", "halt"))
    push_index = next(i for i, entry in enumerate(order) if entry[0] == "push")
    assert halt_index < push_index
    push.assert_called_once()
    assert push.call_args.kwargs.get("force") is True
    assert append.call_count >= 1


def test_long_reason_is_one_line_and_shortened(project):
    task = Task(id="task_long", spec="Spec")
    reason = "first line\n" + ("x" * 2000) + "\nlast line"
    order, append_patch, push_patch = _with_live_order(project)
    with append_patch, push_patch:
        result, _ = _run_execute(
            project, task, _args(project), graph=RuntimeError(reason),
        )

    assert result == 1
    halt = _halt_event(project).data
    assert "\n" not in halt["reason"]
    assert len(halt["reason"]) <= 500
    assert halt["reason"].startswith("Failed to build graph: first line")


def test_plan_task_that_cannot_start_is_recorded_errored(project):
    from snodo.mcp.planner import PlannerMCP

    plan_dir = project.root / ".snodo" / "plans" / "failed_plan"
    wave_dir = plan_dir / "wave_1"
    wave_dir.mkdir(parents=True)
    (plan_dir / "status.json").write_text(json.dumps({
        "plan_name": "failed_plan",
        "tasks": {"task_1_1": {"status": "pending"}},
    }))
    task = Task(
        id="task_1_1", spec="Spec for task 1.1",
        plan_name="failed_plan", plan_wave="1",
    )
    _order, append_patch, push_patch = _with_live_order(project)
    with append_patch, push_patch:
        result, _ = _run_execute(
            project, task, _args(project), graph=RuntimeError("no key"),
        )
    assert result == 1

    planner = PlannerMCP(str(project.root))
    session = project.session_manager.load_session(project.session.session_id)
    status = _task_record_status(planner, "failed_plan", "task_1_1", result, session)
    assert status == "errored"
    recorded = planner.get_status("failed_plan")["tasks"]["task_1_1"]
    assert recorded == "errored" or recorded.get("status") == "errored"


def test_recording_failure_does_not_hide_original_failure(project, capsys, caplog):
    task = Task(id="task_record_fails", spec="Spec")
    caplog.set_level(logging.WARNING, logger="snodo.cli.commands.failed_start")
    real_append = project.audit_log.append_event

    def fail_on_halt(event_type, data):
        if event_type == "halt":
            raise RuntimeError("disk is full")
        return real_append(event_type, data)

    with patch.object(
        project.audit_log, "append_event", side_effect=fail_on_halt,
    ), patch(
        "snodo.infrastructure.cloud_liveness.request_liveness_push",
    ):
        result, _ = _run_execute(
            project, task, _args(project), graph=RuntimeError("cannot build"),
        )

    assert result == 1
    err = capsys.readouterr().err
    assert "Error: Failed to build graph: cannot build" in err
    assert "Could not record halt event" in caplog.text
    assert "disk is full" in caplog.text


def test_recording_failure_from_session_persistence_keeps_exit(project, capsys, caplog):
    task = Task(id="task_session_fails", spec="Spec")
    caplog.set_level(logging.WARNING, logger="snodo.cli.commands.failed_start")
    with patch.object(
        project.session_manager, "update_decision",
        side_effect=RuntimeError("session store broken"),
    ), patch(
        "snodo.infrastructure.cloud_liveness.request_liveness_push",
    ):
        result = _run_execute(
            project, task, _args(project),
            worktree=WorktreeIsolationError("no commits"),
        )

    assert result == 1
    err = capsys.readouterr().err
    assert "Error: no commits" in err
    assert "Could not store halt in session" in caplog.text
    assert "session store broken" in caplog.text
    assert _halt_event(project).data["reason"] == "no commits"
