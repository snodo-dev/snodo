"""Tests for queue runner orchestration (ADR 053)."""

import json
import os
import socket
import subprocess
import sys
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


@pytest.mark.parametrize("position", ["end", "front"])
def test_queue_run_picks_up_plan_added_while_first_runs(tmp_path, position):
    store = QueueStore(tmp_path)
    store.add("first")
    store.add("second")
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan == "first":
            store.add("added")
            if position == "front":
                store.move("added", front=True)
        return 0

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, True, 1,
    ) == 0
    expected = ["first", "second", "added"] if position == "end" else ["first", "added", "second"]
    assert calls == expected


def test_queue_run_uses_order_changed_while_first_runs(tmp_path):
    store = QueueStore(tmp_path)
    for plan in ("first", "second", "third"):
        store.add(plan)
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan == "first":
            store.move("third", front=True)
        return 0

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, True, 1,
    ) == 0
    assert calls == ["first", "third", "second"]


def test_queue_run_skips_plan_removed_while_first_runs(tmp_path):
    store = QueueStore(tmp_path)
    for plan in ("first", "second", "third"):
        store.add(plan)
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan == "first":
            store.remove("second")
        return 0

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, True, 1,
    ) == 0
    assert calls == ["first", "third"]


@pytest.mark.parametrize("non_blocking", [False, True])
def test_queue_run_does_not_retry_failed_plan_after_rereading(tmp_path, non_blocking):
    store = QueueStore(tmp_path)
    store.add("stuck")
    store.add("later")
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan == "stuck":
            store.add("added")
        return int(args.plan == "stuck")

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, non_blocking, 1,
    ) == 1
    expected = ["stuck", "later", "added"] if non_blocking else ["stuck"]
    assert calls == expected
    remaining = ["stuck"] if non_blocking else ["stuck", "later", "added"]
    assert store.list_queues()["default"] == remaining


def test_parallel_queue_picks_up_plan_added_while_batch_runs(tmp_path):
    store = QueueStore(tmp_path)
    store.add("first")
    store.add("second")
    barrier = threading.Barrier(2)
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan in {"first", "second"}:
            barrier.wait(timeout=5)
        if args.plan == "first":
            store.add("third")
        return 0

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, True, 2,
    ) == 0
    assert sorted(calls) == ["first", "second", "third"]
    assert calls[-1] == "third"
    assert store.list_queues()["default"] == []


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


def test_named_queues_pick_up_plans_added_while_running(tmp_path, monkeypatch):
    store = QueueStore(tmp_path)
    store.create_queue("other")
    store.add("one")
    store.add("two", "other")
    monkeypatch.setattr(
        "snodo.cli.commands.queue_run_cmd.require_project_root", lambda: tmp_path,
    )
    monkeypatch.setattr(
        "snodo.cli.commands.load_protocol",
        lambda _: SimpleNamespace(queue=SimpleNamespace(non_blocking=False, parallel_runs=1)),
    )
    barrier = threading.Barrier(2)
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan in {"one", "two"}:
            barrier.wait(timeout=5)
            if args.plan == "one":
                store.add("default-added")
            else:
                store.add("other-added", "other")
        return 0

    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", run)

    assert _queue_run(queues="default,other") == 0
    assert sorted(calls) == ["default-added", "one", "other-added", "two"]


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


def _dead_process_pid():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def _write_plan_task_record(root, task_id="ticket", **state):
    plan_dir = root / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {task_id: {"status": "in_progress"}},
    }))
    task_dir = root / ".snodo" / "tasks" / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "status": "running", **state,
    }))


def test_plan_is_running_accepts_matching_live_task_process(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running
    import psutil

    pid = os.getpid()
    _write_plan_task_record(
        tmp_path,
        pid=pid,
        process_started_at=psutil.Process(pid).create_time(),
        process_host=socket.gethostname(),
    )

    assert _plan_is_running(tmp_path, "alpha") is True


def test_plan_is_running_ignores_dead_task_process(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    _write_plan_task_record(
        tmp_path,
        pid=_dead_process_pid(),
        process_started_at=1.0,
        process_host=socket.gethostname(),
    )

    assert _plan_is_running(tmp_path, "alpha") is False


def test_plan_is_running_rejects_reused_pid(tmp_path, monkeypatch):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    monkeypatch.setattr(
        "snodo.cli.commands.queue_run_cmd.process_identity_matches",
        lambda *args: False,
    )
    _write_plan_task_record(
        tmp_path,
        pid=os.getpid(),
        process_started_at=1.0,
        process_host=socket.gethostname(),
    )

    assert _plan_is_running(tmp_path, "alpha") is False


def test_plan_is_running_treats_other_machine_as_unknown(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    _write_plan_task_record(
        tmp_path,
        pid=_dead_process_pid(),
        process_started_at=1.0,
        process_host="another-machine",
    )

    assert _plan_is_running(tmp_path, "alpha") is True


def test_plan_is_running_without_any_run_record_is_false(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    (tmp_path / ".snodo" / "jobs").mkdir(parents=True)

    assert _plan_is_running(tmp_path, "alpha") is False


def test_queue_run_resumes_interrupted_plan_with_one_notice(tmp_path, capsys):
    store = QueueStore(tmp_path)
    store.add("alpha")
    _write_plan_task_record(
        tmp_path,
        pid=_dead_process_pid(),
        process_started_at=1.0,
        process_host=socket.gethostname(),
    )
    status_path = tmp_path / ".snodo" / "plans" / "alpha" / "status.json"
    status = json.loads(status_path.read_text())
    status["tasks"]["already_done"] = "completed"
    status_path.write_text(json.dumps(status))
    calls = []

    def run(args):
        calls.append(args.plan)
        current = json.loads(status_path.read_text())
        assert current["tasks"]["already_done"] == "completed"
        return 0

    assert _run_queue(
        store, "default", tmp_path, run, SimpleNamespace,
        ".snodo/protocol.yml", False, False, 1,
    ) == 0
    assert calls == ["alpha"]
    assert capsys.readouterr().out == (
        "Queue 'default' plan 'alpha': earlier run ended without finishing; continuing.\n"
    )
    assert store.list_queues()["default"] == []


def test_plan_is_running_finds_live_task_without_status(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running
    import psutil

    plan_dir = tmp_path / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        "waves:\n  - tasks:\n      - ticket\n"
    )
    pid = os.getpid()
    task_dir = tmp_path / ".snodo" / "tasks" / "ticket"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "status": "running",
        "pid": pid,
        "process_started_at": psutil.Process(pid).create_time(),
        "process_host": socket.gethostname(),
    }))

    assert _plan_is_running(tmp_path, "alpha") is True


def test_plan_is_running_ignores_dead_plan_job(tmp_path):
    from snodo.cli.commands.queue_run_cmd import _plan_is_running

    plan_dir = tmp_path / ".snodo" / "plans" / "alpha"
    plan_dir.mkdir(parents=True)
    status = plan_dir / "status.json"
    status.write_text(json.dumps({"tasks": {}}))
    os.utime(status, (100, 100))
    job_dir = tmp_path / ".snodo" / "jobs" / "j_dead"
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps({"plan_name": "alpha"}))
    (job_dir / "state.json").write_text(json.dumps({
        "status": "running",
        "pid": _dead_process_pid(),
        "process_started_at": 1.0,
        "process_host": socket.gethostname(),
    }))

    assert _plan_is_running(tmp_path, "alpha") is False


# --- Base branch launch option (queue run) ---

_BASE_ENV = "SNODO_BASE_BRANCH"


@pytest.fixture(autouse=True)
def _clear_base_branch_pin(monkeypatch):
    monkeypatch.delenv(_BASE_ENV, raising=False)


def _git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True,
    )


def _git_project(tmp_path, branches=("release",)):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-m", "initial")
    for branch in branches:
        if branch != "main":
            _git(root, "branch", branch)
    return root


def _queue_protocol(protocol_base=None, delivery="local_merge"):
    protocol = SimpleNamespace(
        queue=SimpleNamespace(non_blocking=False, parallel_runs=1),
        execution=SimpleNamespace(base_branch=protocol_base),
        initial_mode="producer",
    )
    protocol.delivery_for = lambda _mode: delivery
    return protocol


def _wire_queue_project(tmp_path, monkeypatch, root, protocol, plans=("work",)):
    store = QueueStore(root)
    for plan in plans:
        store.add(plan)
    monkeypatch.setattr(
        "snodo.cli.commands.queue_run_cmd.require_project_root", lambda: root,
    )
    monkeypatch.setattr("snodo.cli.commands.load_protocol", lambda _: protocol)
    return store


def test_queue_delivery_names_plans_added_during_run(tmp_path, monkeypatch):
    root = _git_project(tmp_path)
    protocol = _queue_protocol(delivery="push_branch")
    store = _wire_queue_project(
        tmp_path, monkeypatch, root, protocol, plans=("first", "second"),
    )
    calls = []

    def run(args):
        calls.append(args.plan)
        if args.plan == "first":
            store.add("third")
        return 0

    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", run)
    monkeypatch.setattr("snodo.project.get_project_id", lambda _root: ("project", ""))
    monkeypatch.setattr("snodo.infrastructure.audit.get_audit_log", lambda **_kwargs: None)
    delivered = {}

    def deliver(_root, _branch, _queue, intent, _policy, _mode, _audit):
        delivered["intent"] = intent
        return 0

    monkeypatch.setattr("snodo.cli.commands.run_merge._deliver_plan_integration", deliver)

    assert _queue_run() == 0
    assert calls == ["first", "second", "third"]
    assert delivered["intent"] == "Plans: first, second, third"


@pytest.mark.parametrize(
    ("option", "protocol_base", "expected_requested", "expected_pin"),
    [
        ("option-base", "protocol-base", "option-base", "option-base"),
        (None, "protocol-base", "protocol-base", "protocol-base"),
        (None, None, None, "default-base"),
    ],
)
def test_queue_run_base_branch_precedence(
    tmp_path, monkeypatch, capsys, option, protocol_base, expected_requested, expected_pin,
):
    root = tmp_path / "project"
    root.mkdir()
    requested = []
    pins = {"option-base": "option-base", "protocol-base": "protocol-base", None: "default-base"}

    def fake_resolve(project_root, value=None):
        requested.append(value)
        return pins[value]

    monkeypatch.setattr("snodo.tools.git.resolve_base_branch_to_pin", fake_resolve)
    protocol = _queue_protocol(protocol_base=protocol_base)
    _wire_queue_project(tmp_path, monkeypatch, root, protocol)
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append((args.plan, os.environ.get(_BASE_ENV))) or 0,
    )

    assert _queue_run(base_branch=option) == 0
    assert requested == [expected_requested]
    assert seen == [("work", expected_pin)]
    out = capsys.readouterr().out
    assert f"Base branch: {expected_pin}" in out
    assert _BASE_ENV not in os.environ


def test_queue_run_resolves_base_once_for_all_plans(tmp_path, monkeypatch, capsys):
    root = tmp_path / "project"
    root.mkdir()
    calls = []

    def fake_resolve(project_root, value=None):
        calls.append(value)
        return "release"

    monkeypatch.setattr("snodo.tools.git.resolve_base_branch_to_pin", fake_resolve)
    protocol = _queue_protocol()
    _wire_queue_project(tmp_path, monkeypatch, root, protocol, plans=("first", "second"))
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append((args.plan, os.environ.get(_BASE_ENV))) or 0,
    )

    assert _queue_run(base_branch="release") == 0
    assert calls == ["release"]
    assert seen == [("first", "release"), ("second", "release")]
    out = capsys.readouterr().out
    assert out.count("Base branch: release") == 1
    assert _BASE_ENV not in os.environ


def test_queue_run_records_base_branch_in_integration_file(tmp_path, monkeypatch):
    root = _git_project(tmp_path)
    protocol = _queue_protocol(delivery="change_request")
    _wire_queue_project(tmp_path, monkeypatch, root, protocol)
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append(os.environ.get(_BASE_ENV)) or 1,
    )

    assert _queue_run(base_branch="release") == 1
    assert seen == ["release"]
    meta = root / ".snodo" / "queue-integration" / "default.json"
    record = json.loads(meta.read_text())
    assert record["base_branch"] == "release"
    assert record["branch"] == "queue/default/integration"
    assert record["base_sha"] == _git(root, "rev-parse", "release").stdout.strip()
    assert _BASE_ENV not in os.environ


def test_queue_run_resume_reuses_recorded_base(tmp_path, monkeypatch, capsys):
    root = _git_project(tmp_path)
    meta_dir = root / ".snodo" / "queue-integration"
    meta_dir.mkdir(parents=True)
    meta = meta_dir / "default.json"
    meta.write_text(json.dumps({
        "branch": "queue/default/integration",
        "base_sha": _git(root, "rev-parse", "main").stdout.strip(),
        "base_branch": "release",
    }))
    # The protocol field now names another base; the recorded base still wins
    # when no option is given on resume.
    protocol = _queue_protocol(protocol_base="main")
    _wire_queue_project(tmp_path, monkeypatch, root, protocol)
    resolve_calls = []

    def fake_resolve(project_root, value=None):
        resolve_calls.append(value)
        return value or "main"

    monkeypatch.setattr("snodo.tools.git.resolve_base_branch_to_pin", fake_resolve)
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append(os.environ.get(_BASE_ENV)) or 0,
    )

    assert _queue_run() == 0
    assert resolve_calls == []
    assert seen == ["release"]
    out = capsys.readouterr().out
    assert "Base branch: release" in out
    assert json.loads(meta.read_text())["base_branch"] == "release"
    assert _BASE_ENV not in os.environ


def test_queue_run_refuses_different_base_on_resume(tmp_path, monkeypatch, capsys):
    root = _git_project(tmp_path)
    meta_dir = root / ".snodo" / "queue-integration"
    meta_dir.mkdir(parents=True)
    (meta_dir / "default.json").write_text(json.dumps({
        "branch": "queue/default/integration",
        "base_sha": _git(root, "rev-parse", "main").stdout.strip(),
        "base_branch": "release",
    }))
    protocol = _queue_protocol()
    _wire_queue_project(tmp_path, monkeypatch, root, protocol)
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append(args.plan) or 0,
    )

    assert _queue_run(base_branch="main") == 1
    assert seen == []
    captured = capsys.readouterr()
    assert "release" in captured.err
    assert "main" in captured.err
    assert "cannot change base" in captured.err
    assert "Base branch:" not in captured.out
    assert _BASE_ENV not in os.environ


def test_queue_run_refuses_different_base_already_pinned(tmp_path, monkeypatch, capsys):
    root = _git_project(tmp_path)
    protocol = _queue_protocol()
    _wire_queue_project(tmp_path, monkeypatch, root, protocol)
    monkeypatch.setenv(_BASE_ENV, "main")
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append(args.plan) or 0,
    )

    assert _queue_run(base_branch="release") == 1
    assert seen == []
    captured = capsys.readouterr()
    assert "release" in captured.err
    assert "main" in captured.err
    assert "already pinned" in captured.err
    assert os.environ[_BASE_ENV] == "main"


def test_queue_run_without_base_behaves_as_before(tmp_path, monkeypatch, capsys):
    root = _git_project(tmp_path)
    protocol = _queue_protocol()
    _wire_queue_project(tmp_path, monkeypatch, root, protocol)
    through_plan = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: through_plan.append(os.environ.get(_BASE_ENV)) or 0,
    )

    assert _queue_run() == 0
    assert through_plan == ["main"]
    assert "Base branch: main" in capsys.readouterr().out
    assert _BASE_ENV not in os.environ


def test_queue_run_cli_accepts_base_branch(monkeypatch):
    import snodo.cli.commands.queue_run_cmd as queue_run_cmd
    from snodo.cli.main import app
    from typer.testing import CliRunner

    captured = []
    monkeypatch.setattr(
        queue_run_cmd, "_queue_run",
        lambda *args: captured.append(args) or 0,
    )
    result = CliRunner().invoke(app, ["queue", "run", "--base-branch", "release"])
    assert result.exit_code == 0, result.output
    assert captured and captured[0][6] == "release"
    assert captured[0][7] is False


# --- Queue-end cloud event push ---


def _wire_queue_end_push_test(tmp_path, monkeypatch, run):
    monkeypatch.setattr(
        "snodo.cli.commands.queue_run_cmd.require_project_root", lambda: tmp_path,
    )
    monkeypatch.setattr(
        "snodo.cli.commands.load_protocol",
        lambda _: SimpleNamespace(queue=SimpleNamespace(non_blocking=False, parallel_runs=1)),
    )
    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", run)


@pytest.mark.parametrize("runner_code", [0, 1])
def test_queue_end_pushes_pending_events_once_after_runner(
    tmp_path, monkeypatch, runner_code,
):
    from snodo.cli.commands import queue_run_cmd

    store = QueueStore(tmp_path)
    store.add("work")
    events = []

    def run(args):
        events.append(("run", args.plan))
        return runner_code

    def push(project_root):
        events.append(("push", project_root))

    _wire_queue_end_push_test(tmp_path, monkeypatch, run)
    monkeypatch.setattr(queue_run_cmd, "push_pending_events", push)

    assert _queue_run() == runner_code
    assert events == [("run", "work"), ("push", tmp_path)]


def test_queue_end_push_runs_once_after_runner_exception(tmp_path, monkeypatch):
    from snodo.cli.commands import queue_run_cmd

    store = QueueStore(tmp_path)
    store.add("work")
    events = []

    def run(args):
        events.append(("run", args.plan))
        raise RuntimeError("runner exploded")

    def push(project_root):
        events.append(("push", project_root))

    _wire_queue_end_push_test(tmp_path, monkeypatch, run)
    monkeypatch.setattr(queue_run_cmd, "push_pending_events", push)

    with pytest.raises(RuntimeError, match="runner exploded"):
        _queue_run()
    assert events == [("run", "work"), ("push", tmp_path)]


def test_queue_end_push_runs_once_for_multiple_queues(tmp_path, monkeypatch):
    from snodo.cli.commands import queue_run_cmd

    store = QueueStore(tmp_path)
    store.create_queue("other")
    store.add("one", "default")
    store.add("two", "other")
    runs = []
    pushes = []

    def run(args):
        runs.append(args.plan)
        return 0

    _wire_queue_end_push_test(tmp_path, monkeypatch, run)
    monkeypatch.setattr(
        queue_run_cmd, "push_pending_events", lambda root: pushes.append(root),
    )

    assert _queue_run(queues="default,other") == 0
    assert sorted(runs) == ["one", "two"]
    assert pushes == [tmp_path]


def test_queue_end_push_failure_does_not_change_return_code(tmp_path, monkeypatch, caplog):
    import logging

    from snodo.cli.commands import queue_run_cmd

    store = QueueStore(tmp_path)
    store.add("work")
    _wire_queue_end_push_test(tmp_path, monkeypatch, lambda args: 1)

    def push(_project_root):
        raise RuntimeError("push exploded")

    monkeypatch.setattr(queue_run_cmd, "push_pending_events", push)
    with caplog.at_level(logging.DEBUG, logger="snodo.cli.commands.queue_run_cmd"):
        assert _queue_run() == 1
    assert "queue end cloud push skipped" in caplog.text


def test_queue_end_push_failure_does_not_hide_runner_exception(tmp_path, monkeypatch, caplog):
    import logging

    from snodo.cli.commands import queue_run_cmd

    store = QueueStore(tmp_path)
    store.add("work")

    def run(_args):
        raise ValueError("runner exploded")

    _wire_queue_end_push_test(tmp_path, monkeypatch, run)

    def push(_project_root):
        raise RuntimeError("push exploded")

    monkeypatch.setattr(queue_run_cmd, "push_pending_events", push)
    with caplog.at_level(logging.DEBUG, logger="snodo.cli.commands.queue_run_cmd"):
        with pytest.raises(ValueError, match="runner exploded"):
            _queue_run()
    assert "queue end cloud push skipped" in caplog.text
