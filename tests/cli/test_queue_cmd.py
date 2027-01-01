"""CLI coverage for the ADR 053 queue commands."""

import json
import socket
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from snodo.cli.main import app
from snodo.infrastructure.queue_store import QueueStore


def _plan(root, name, tasks, states=None):
    plan_dir = root / ".snodo" / "plans" / name
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        "intent: test\nwaves:\n  - id: 1\n    tasks:\n"
        + "".join(f"      - {task}\n" for task in tasks)
    )
    (plan_dir / "status.json").write_text(json.dumps({"tasks": states or {}}))


def _project(tmp_path, monkeypatch):
    (tmp_path / ".snodo").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "snodo.infrastructure.paths.require_project_root", lambda: str(tmp_path)
    )
    return tmp_path


def test_queue_list_shows_order_and_status_from_plan_records(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _plan(root, "first", ["1.1_one", "1.2_two"], {"1.1_one": "completed"})
    _plan(root, "second", ["1.1_three"], {"1.1_three": {"status": "blocked"}})
    store = QueueStore(root)
    store.add("first")
    store.add("second")
    store.move("second", front=True)

    result = CliRunner().invoke(app, ["queue"])
    assert result.exit_code == 0, result.output
    assert result.output.index("second [blocked]") < result.output.index("first [pending]")

    result = CliRunner().invoke(app, ["queue", "--json"])
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.queue.v1"
    assert payload["queues"]["default"] == [
        {"name": "second", "status": "blocked"},
        {"name": "first", "status": "pending"},
    ]


def test_queue_create_refuses_duplicate_and_json_reports_it(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    runner = CliRunner()
    created = runner.invoke(app, ["queue", "create", "build"])
    assert created.exit_code == 0, created.output
    assert "Created queue: build" in created.output

    duplicate = runner.invoke(app, ["queue", "create", "build"])
    assert duplicate.exit_code == 1
    assert "Queue already exists: build" in duplicate.stderr

    duplicate_json = runner.invoke(app, ["queue", "create", "build", "--json"])
    assert duplicate_json.exit_code == 1
    assert json.loads(duplicate_json.stdout) == {
        "schema": "snodo.queue.create.v1",
        "ok": False,
        "error": "Queue already exists: build",
    }
    assert QueueStore(root).list_queues() == {"default": [], "build": []}


def test_queue_move_supports_destination_and_positions(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    store = QueueStore(root)
    store.create_queue("other")
    for name in ("a", "b", "c"):
        store.add(name)
    runner = CliRunner()

    result = runner.invoke(app, ["queue", "move", "b", "--to", "other", "--front"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["queue", "move", "a", "--to", "other", "--before", "b", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "schema": "snodo.queue.move.v1", "ok": True, "plan": "a",
        "queue": "other", "position": "before", "anchor": "b",
    }
    assert QueueStore(root).list_queues() == {
        "default": ["c"], "other": ["a", "b"],
    }


def test_queue_move_refuses_running_plan(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _plan(root, "busy", ["1.1_work"], {"1.1_work": "in_progress"})
    QueueStore(root).add("busy")
    result = CliRunner().invoke(app, ["queue", "move", "busy", "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.queue.move.v1"
    assert payload["error"] == "Cannot move plan while it is running: busy"
    assert QueueStore(root).list_queues() == {"default": ["busy"]}


def test_queue_move_allows_plan_after_crashed_run(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _plan(root, "busy", ["1.1_work"], {"1.1_work": "in_progress"})
    store = QueueStore(root)
    store.create_queue("other")
    store.add("busy")
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    task_dir = root / ".snodo" / "tasks" / "1.1_work"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "status": "running",
        "pid": process.pid,
        "process_started_at": 1.0,
        "process_host": socket.gethostname(),
    }))

    result = CliRunner().invoke(app, ["queue", "move", "busy", "--to", "other", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["queue"] == "other"
    assert store.list_queues() == {"default": [], "other": ["busy"]}


def test_queue_remove_takes_plan_from_any_queue_without_touching_records(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _plan(root, "stale", ["1.1_work"], {"1.1_work": "blocked"})
    store = QueueStore(root)
    store.create_queue("later")
    store.add("stale", "later")
    plan_dir = root / ".snodo" / "plans" / "stale"
    original_plan = (plan_dir / "plan.yml").read_bytes()
    original_status = (plan_dir / "status.json").read_bytes()

    result = CliRunner().invoke(app, ["queue", "remove", "stale", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "schema": "snodo.queue.remove.v1", "ok": True,
        "plan": "stale", "queue": "later",
    }
    assert store.list_queues() == {"default": [], "later": []}
    assert (plan_dir / "plan.yml").read_bytes() == original_plan
    assert (plan_dir / "status.json").read_bytes() == original_status


def test_queue_remove_reports_unqueued_and_running_plans(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    runner = CliRunner()
    missing = runner.invoke(app, ["queue", "remove", "missing", "--json"])
    assert missing.exit_code == 1
    assert json.loads(missing.stdout)["error"] == "Plan is not queued: missing"

    _plan(root, "busy", ["1.1_work"], {"1.1_work": "in_progress"})
    QueueStore(root).add("busy")
    running = runner.invoke(app, ["queue", "remove", "busy", "--json"])
    assert running.exit_code == 1
    assert json.loads(running.stdout)["error"] == "Cannot remove plan while it is running: busy"
    assert QueueStore(root).list_queues() == {"default": ["busy"]}


@pytest.mark.parametrize("concurrency", [1, 2])
def test_queue_run_passes_token_stats_to_each_plan(tmp_path, monkeypatch, concurrency):
    from types import SimpleNamespace

    from snodo.cli.commands.queue_run_cmd import _run_queue

    root = _project(tmp_path, monkeypatch)
    (root / ".snodo" / "plans").mkdir()
    monkeypatch.setattr(
        "snodo.infrastructure.state.read_state",
        lambda _root: SimpleNamespace(current_mode=None),
    )

    class Store:
        plans = ["first", "second"]

        def list_queues(self):
            return {"default": list(self.plans)}

        def remove(self, plan):
            self.plans.remove(plan)

    seen = []

    def run_plan(args):
        seen.append(args)
        return 0

    result = _run_queue(
        Store(), "default", root, run_plan,
        lambda **kwargs: SimpleNamespace(**kwargs),
        ".snodo/protocol.yml", False, True, concurrency,
        token_stats=True,
    )

    assert result == 0
    assert [args.plan for args in seen] == ["first", "second"]
    assert all(args.token_stats for args in seen)


def test_queue_run_token_stats_is_opt_in(tmp_path, monkeypatch):
    import snodo.cli.commands.queue_run_cmd as queue_run_cmd

    _project(tmp_path, monkeypatch)
    passed = []
    monkeypatch.setattr(
        queue_run_cmd, "_queue_run",
        lambda *args: passed.append(args[-1]) or 0,
    )

    runner = CliRunner()
    without_flag = runner.invoke(app, ["queue", "run"])
    with_flag = runner.invoke(app, ["queue", "run", "--token-stats"])

    assert without_flag.exit_code == 0, without_flag.output
    assert with_flag.exit_code == 0, with_flag.output
    assert "Usage:" not in without_flag.output
    assert "Usage:" not in with_flag.output
    assert passed == [False, True]
