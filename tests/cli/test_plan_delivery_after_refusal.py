"""A refused wave delivery stops failing a plan once the work has landed."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from snodo.cli.commands import load_protocol
from snodo.cli.commands.plan_run import _run_plan
from snodo.cli.commands.queue_run_cmd import _run_queue
from snodo.cli.commands.run_cmd import RunArgs
from snodo.infrastructure.queue_store import QueueStore
from snodo.infrastructure.worktree import worktree_dir
from snodo.mcp.planner import PlannerMCP
from snodo.tools.git import BASE_BRANCH_ENV
from tests.cli.test_plan_execution import (
    _create_mock_plan,
    _init_git_project,
    _make_plan_args,
    plan_project_env as _plan_project_env,
)


@pytest.fixture
def plan_project_env(tmp_path, monkeypatch):
    return _plan_project_env.__wrapped__(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def _no_leaked_environment_pins(monkeypatch):
    for name in (
        BASE_BRANCH_ENV,
        "SNODO_PLAN_INTEGRATION_BRANCH",
        "SNODO_QUEUE_INTEGRATION_BRANCH",
    ):
        monkeypatch.delenv(name, raising=False)


def _write_protocol(project_dir):
    content = (
        'protocol_id: "delivery_after_refusal"\n'
        'name: "Delivery After Refusal Protocol"\n'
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
        '      test_command: "test ! -f refuse-once.txt"\n'
        '    criteria: ["Pass"]\n'
        'disagreement_policy: "unanimous"\n'
        'execution:\n'
        '  delivery: "local_merge"\n'
    )
    (project_dir / ".snodo" / "protocol.yml").write_text(content)


def _git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _worktree(planner, plan_name):
    return worktree_dir(str(planner.project_root)) / plan_name / "integration"


def _commit_files(planner, plan_name, message, files, removed=()):
    integration = _worktree(planner, plan_name)
    for name, content in files.items():
        (integration / name).write_text(content)
        _git(integration, "add", name)
    for name in removed:
        _git(integration, "rm", "-q", name)
    _git(integration, "commit", "-qm", message)


def test_refused_first_delivery_then_later_delivery_succeeds(plan_project_env, capsys):
    _write_protocol(plan_project_env)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "refused-then-landed")
    _init_git_project(plan_project_env).close()

    def execute(planner_arg, args_arg, protocol, model, wave_id, task_id, model_source="default"):
        if str(wave_id) == "1":
            _commit_files(
                planner_arg, args_arg.plan, f"work {task_id}",
                {"wave1.txt": "one\n", "refuse-once.txt": "temporary\n"},
            )
        else:
            _commit_files(
                planner_arg, args_arg.plan, f"work {task_id}",
                {"wave2.txt": "two\n"}, removed=("refuse-once.txt",),
            )
        planner_arg.update_status(args_arg.plan, task_id, "completed")
        return True

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        result = _run_plan(_make_plan_args(plan_name))

    assert result == 0
    captured = capsys.readouterr()
    assert "Refused merge for plan/refused-then-landed/integration" in captured.err
    assert "Combined-work check" in captured.err
    assert "✓ Merged plan/refused-then-landed/integration into the base branch" in captured.out
    main_files = set(_git(plan_project_env, "ls-tree", "-r", "--name-only", "main").splitlines())
    assert {"wave1.txt", "wave2.txt"} <= main_files
    status = planner.get_status(plan_name)
    assert all(entry["status"] == "completed" for entry in status["tasks"].values())


def test_queue_continues_to_next_plan_after_refusal_then_landed(plan_project_env, capsys):
    _write_protocol(plan_project_env)
    planner = PlannerMCP(plan_project_env)
    _create_mock_plan(planner, "first-plan")
    _init_git_project(plan_project_env).close()
    store = QueueStore(plan_project_env)
    store.list_queues()
    _create_mock_plan(planner, "next-plan")
    store.add("next-plan")

    def execute(planner_arg, args_arg, protocol, model, wave_id, task_id, model_source="default"):
        if args_arg.plan == "first-plan":
            if str(wave_id) == "1":
                _commit_files(
                    planner_arg, args_arg.plan, f"work {task_id}",
                    {"first-wave1.txt": "one\n", "refuse-once.txt": "temporary\n"},
                )
            else:
                _commit_files(
                    planner_arg, args_arg.plan, f"work {task_id}",
                    {"first-wave2.txt": "two\n"}, removed=("refuse-once.txt",),
                )
        else:
            _commit_files(
                planner_arg, args_arg.plan, f"work {task_id}",
                {f"next-wave{wave_id}-{task_id}.txt": "next\n"},
            )
        planner_arg.update_status(args_arg.plan, task_id, "completed")
        return True

    protocol_obj = load_protocol(Path(".snodo/protocol.yml"))
    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        result = _run_queue(
            store, "default", plan_project_env, _run_plan, RunArgs,
            ".snodo/protocol.yml", True, False, 1, protocol_config=protocol_obj,
        )

    assert result == 0
    assert "Refused merge for plan/first-plan/integration" in capsys.readouterr().err
    assert store.list_queues().get("default", []) == []
    next_status = planner.get_status("next-plan")["tasks"]
    assert all(entry["status"] == "completed" for entry in next_status.values())
    main_files = set(_git(plan_project_env, "ls-tree", "-r", "--name-only", "main").splitlines())
    assert "next-wave1-task_1_1.txt" in main_files


def test_last_delivery_refused_keeps_failure(plan_project_env, capsys):
    _write_protocol(plan_project_env)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "last-refused")
    _init_git_project(plan_project_env).close()

    def execute(planner_arg, args_arg, protocol, model, wave_id, task_id, model_source="default"):
        if str(wave_id) == "1":
            _commit_files(
                planner_arg, args_arg.plan, f"work {task_id}",
                {"wave1.txt": "one\n"},
            )
        else:
            _commit_files(
                planner_arg, args_arg.plan, f"work {task_id}",
                {"wave2.txt": "two\n", "refuse-once.txt": "temporary\n"},
            )
        planner_arg.update_status(args_arg.plan, task_id, "completed")
        return True

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        result = _run_plan(_make_plan_args(plan_name))

    assert result == 1
    captured = capsys.readouterr()
    assert "Refused merge for plan/last-refused/integration" in captured.err
    assert "Plan progress: 2/2 completed" in captured.out
    main_files = set(_git(plan_project_env, "ls-tree", "-r", "--name-only", "main").splitlines())
    assert "wave1.txt" in main_files
    assert "wave2.txt" not in main_files


def test_blocked_task_after_refused_delivery_keeps_failure(plan_project_env, capsys):
    _write_protocol(plan_project_env)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "blocked-after-refusal")
    _init_git_project(plan_project_env).close()

    def execute(planner_arg, args_arg, protocol, model, wave_id, task_id, model_source="default"):
        if str(wave_id) == "1":
            _commit_files(
                planner_arg, args_arg.plan, f"work {task_id}",
                {"wave1.txt": "one\n", "refuse-once.txt": "temporary\n"},
            )
            planner_arg.update_status(args_arg.plan, task_id, "completed")
            return True
        planner_arg.update_status(args_arg.plan, task_id, "blocked")
        return False

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        result = _run_plan(_make_plan_args(plan_name))

    assert result == 1
    captured = capsys.readouterr()
    assert "Refused merge for plan/blocked-after-refusal/integration" in captured.err
    assert "Plan unfinished: blocked task(s) task_2_1" in captured.out
    status = planner.get_status(plan_name)["tasks"]
    assert status["task_1_1"]["status"] == "completed"
    assert status["task_2_1"]["status"] == "blocked"
