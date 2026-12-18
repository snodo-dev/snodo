"""Tests for queue runner orchestration (ADR 053)."""

import json
import os
import threading
from types import SimpleNamespace

import pytest

from snodo.cli.commands.queue_run_cmd import _queue_run, _run_queue
from snodo.infrastructure.queue_store import QueueStore


def test_runs_default_and_removes_completed_plans(tmp_path):
    store = QueueStore(tmp_path)
    store.add("first")
    store.add("second")
    calls = []

    def run(args):
        calls.append(args.plan)
        return 0

    assert _run_queue(store, "default", tmp_path, run, SimpleNamespace,
                      ".snodo/protocol.yml", True, False, 1) == 0
    assert calls == ["first", "second"]
    assert store.list_queues()["default"] == []


def test_blocking_failure_reports_task_and_does_not_skip(tmp_path, capsys):
    store = QueueStore(tmp_path)
    store.add("stuck")
    store.add("later")
    plan_dir = tmp_path / ".snodo" / "plans" / "stuck"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        "waves:\n  - tasks:\n      - 1.1_build\n"
    )
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {"1.1_build": {"status": "blocked", "reason": "needs input"}},
    }))
    calls = []

    assert _run_queue(
        store, "default", tmp_path,
        lambda args: calls.append(args.plan) or 1,
        SimpleNamespace, ".snodo/protocol.yml", False, False, 1,
    ) == 1
    assert calls == ["stuck"]
    output = capsys.readouterr().out
    assert output == "Queue 'default' stopped at plan 'stuck', task '1.1_build': needs input\n"


def test_non_blocking_keeps_failed_plan_and_runs_next(tmp_path, capsys):
    store = QueueStore(tmp_path)
    store.add("stuck")
    store.add("later")
    (tmp_path / ".snodo" / "plans" / "stuck").mkdir(parents=True)
    (tmp_path / ".snodo" / "plans" / "stuck" / "plan.yml").write_text(
        "waves:\n  - tasks:\n      - build_task\n"
    )
    (tmp_path / ".snodo" / "plans" / "stuck" / "status.json").write_text(
        json.dumps({"tasks": {"build_task": {"status": "errored"}}})
    )
    calls = []

    def run(args):
        calls.append(args.plan)
        return int(args.plan == "stuck")

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, True, 1,
    ) == 1
    assert calls == ["stuck", "later"]
    assert store.list_queues()["default"] == ["stuck"]
    output = capsys.readouterr().out
    assert output == (
        "Queue 'default' plan 'stuck' did not finish; continuing with the next plan, "
        "task 'build_task': errored\n"
    )
    assert "stopped" not in output


def test_all_completed_nonzero_exit_reports_delivery_failure(tmp_path):
    plan_dir = tmp_path / ".snodo" / "plans" / "delayed"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("waves:\n  - tasks:\n      - build_task\n")
    (plan_dir / "status.json").write_text(
        json.dumps({"tasks": {"build_task": {"status": "completed"}}})
    )

    from snodo.cli.commands.queue_run_cmd import _failure_detail

    assert _failure_detail(tmp_path, "delayed") == (
        "(plan)",
        "all tasks completed but plan delivery did not finish; check `snodo plan status delayed` "
        "and the delivery refusal text printed above",
    )


def test_not_completed_task_keeps_runner_reason(tmp_path):
    plan_dir = tmp_path / ".snodo" / "plans" / "unfinished"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("waves:\n  - tasks:\n      - 1.1_build\n")
    (plan_dir / "status.json").write_text(json.dumps({"tasks": {}}))

    from snodo.cli.commands.queue_run_cmd import _failure_detail

    assert _failure_detail(tmp_path, "unfinished") == (
        "1.1_build", "not completed (plan runner exited unsuccessfully)"
    )


def test_does_not_start_plan_with_active_task_status(tmp_path):
    store = QueueStore(tmp_path)
    store.add("active")
    plan_dir = tmp_path / ".snodo" / "plans" / "active"
    plan_dir.mkdir(parents=True)
    (plan_dir / "status.json").write_text(
        json.dumps({"tasks": {"1.1_build": {"status": "in_progress"}}})
    )
    calls = []

    assert _run_queue(
        store, "default", tmp_path,
        lambda args: calls.append(args.plan) or 0,
        SimpleNamespace, ".snodo/protocol.yml", False, False, 1,
    ) == 1
    assert calls == []


def test_non_blocking_parallel_runs_multiple_plans_at_once(tmp_path):
    store = QueueStore(tmp_path)
    store.add("first")
    store.add("second")
    barrier = threading.Barrier(2)
    calls = []

    def run(args):
        calls.append(args.plan)
        barrier.wait(timeout=5)
        return 0

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, True, 2,
    ) == 0
    assert sorted(calls) == ["first", "second"]
    assert store.list_queues()["default"] == []


@pytest.mark.parametrize("non_blocking", [False, True])
def test_parallel_failure_stops_or_continues_after_current_batch(tmp_path, non_blocking):
    store = QueueStore(tmp_path)
    for plan in "abcd":
        store.add(plan)
    plan_dir = tmp_path / ".snodo" / "plans" / "a"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("waves:\n  - tasks:\n      - 1.1_build\n")
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {"1.1_build": {"status": "errored", "reason": "failed"}},
    }))
    calls = []

    def run(args):
        calls.append(args.plan)
        return int(args.plan == "a")

    result = _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, non_blocking, 2,
    )

    assert result == 1
    assert sorted(calls) == (["a", "b", "c", "d"] if non_blocking else ["a", "b"])
    assert store.list_queues()["default"] == (["a"] if non_blocking else ["a", "c", "d"])


def test_all_runs_queues_in_creation_order_and_reads_defaults(tmp_path, monkeypatch):
    store = QueueStore(tmp_path)
    store.create_queue("later")
    store.add("default-plan")
    store.add("later-plan", "later")
    monkeypatch.setattr("snodo.cli.commands.queue_run_cmd.require_project_root", lambda: tmp_path)
    monkeypatch.setattr(
        "snodo.cli.commands.load_protocol",
        lambda _: SimpleNamespace(queue=SimpleNamespace(non_blocking=False, parallel_runs=1)),
    )
    calls = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: calls.append(args.plan) or 0,
    )

    assert _queue_run(all_queues=True) == 0
    assert calls == ["default-plan", "later-plan"]


def test_queue_runner_arms_and_disarms_liveness_on_failure(tmp_path, monkeypatch):
    store = QueueStore(tmp_path)
    store.add("blocked")
    monkeypatch.setattr("snodo.cli.commands.queue_run_cmd.require_project_root", lambda: tmp_path)
    monkeypatch.setattr(
        "snodo.cli.commands.load_protocol",
        lambda _: SimpleNamespace(queue=SimpleNamespace(non_blocking=False, parallel_runs=1)),
    )
    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", lambda _: 1)
    calls = []
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: calls.append("install"))
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: calls.append("uninstall"))

    assert _queue_run() == 1
    assert calls == ["install", "uninstall"]


def test_named_queues_run_in_parallel(tmp_path, monkeypatch):
    store = QueueStore(tmp_path)
    store.create_queue("other")
    store.add("one", "default")
    store.add("two", "other")
    monkeypatch.setattr("snodo.cli.commands.queue_run_cmd.require_project_root", lambda: tmp_path)
    monkeypatch.setattr(
        "snodo.cli.commands.load_protocol",
        lambda _: SimpleNamespace(queue=SimpleNamespace(non_blocking=False, parallel_runs=1)),
    )
    barrier = threading.Barrier(2)
    calls = []

    def run(args):
        calls.append(args.plan)
        barrier.wait(timeout=5)
        return 0

    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", run)
    assert _queue_run(queues="default,other") == 0
    assert sorted(calls) == ["one", "two"]


def test_plan_is_running_finds_running_job_of_plan(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    plan_dir = tmp_path / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    status = plan_dir / "status.json"
    status.write_text(json.dumps({"tasks": {}}))
    os.utime(status, (100, 100))

    job_dir = tmp_path / ".snodo" / "jobs" / "j_running"
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps({"plan_name": "alpha"}))
    (job_dir / "state.json").write_text(json.dumps({"status": "running"}))

    assert _plan_is_running(tmp_path, "alpha") is True


def test_plan_is_running_ignores_finished_job_and_other_plan(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    plan_dir = tmp_path / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    status = plan_dir / "status.json"
    status.write_text(json.dumps({"tasks": {}}))
    os.utime(status, (100, 100))

    finished = tmp_path / ".snodo" / "jobs" / "j_finished"
    finished.mkdir(parents=True)
    (finished / "task.json").write_text(json.dumps({"plan_name": "alpha"}))
    (finished / "state.json").write_text(json.dumps({"status": "completed"}))

    other = tmp_path / ".snodo" / "jobs" / "j_other"
    other.mkdir(parents=True)
    (other / "task.json").write_text(json.dumps({"plan_name": "beta"}))
    (other / "state.json").write_text(json.dumps({"status": "running"}))

    assert _plan_is_running(tmp_path, "alpha") is False


def test_plan_is_running_does_not_open_finished_job_state(tmp_path, monkeypatch):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running
    from snodo.jobs import JobManager

    plan_dir = tmp_path / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    status = plan_dir / "status.json"
    status.write_text(json.dumps({"tasks": {}}))
    os.utime(status, (100, 100))

    finished = tmp_path / ".snodo" / "jobs" / "j_finished"
    finished.mkdir(parents=True)
    (finished / "task.json").write_text(json.dumps({"plan_name": "alpha"}))
    (finished / "state.json").write_text(json.dumps({"status": "completed"}))
    os.utime(finished, (50, 50))

    loaded = []
    real_load_state = JobManager._load_state

    def counting_load_state(self, job_dir):
        loaded.append(job_dir.name)
        return real_load_state(self, job_dir)

    monkeypatch.setattr(JobManager, "_load_state", counting_load_state)

    assert _plan_is_running(tmp_path, "alpha") is False
    assert "j_finished" not in loaded


def test_plan_is_running_status_shortcut_returns_before_jobs(tmp_path, monkeypatch):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    plan_dir = tmp_path / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {"1.1_build": {"status": "in_progress"}},
    }))

    def fail_manager(*args, **kwargs):
        raise AssertionError("status.json should short-circuit before jobs are read")

    monkeypatch.setattr("snodo.jobs.JobManager", fail_manager)
    assert _plan_is_running(tmp_path, "alpha") is True
