"""Finished, merged plans clean up their worktrees."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml
from git import Repo

from snodo.cli.commands.plan_run import _run_plan
from snodo.infrastructure.worktree import (
    create_worktree,
    list_worktrees,
    merge_task_branch,
    worktree_dir,
)
from snodo.mcp.planner import PlannerMCP
from snodo.tools.git import BASE_BRANCH_ENV

_PROTOCOL = """
protocol_id: "plan_cleanup"
name: "Plan Cleanup Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
validators:
  - validator_id: "quality"
    validator_type: "quality"
    tooling:
      test_command: "true"
    criteria: ["Pass"]
disagreement_policy: "unanimous"
execution:
  delivery: "local_merge"
""".strip()


@pytest.fixture
def plan_env(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / ".snodo").mkdir()
    (root / ".snodo" / "protocol.yml").write_text(_PROTOCOL)
    for name in (
        BASE_BRANCH_ENV,
        "SNODO_PLAN_INTEGRATION_BRANCH",
        "SNODO_QUEUE_INTEGRATION_BRANCH",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(root)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(root))
    return root


def _init_git(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("base\n")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=root, check=True)


def _create_two_wave_plan(planner, name):
    plan_dir = planner.plans_dir / name
    plan_dir.mkdir(parents=True, exist_ok=True)
    plan_data = {
        "name": name,
        "intent": "two waves",
        "waves": [
            {"id": "1", "tasks": ["task_1_1"], "depends_on": []},
            {"id": "2", "tasks": ["task_2_1"], "depends_on": ["1"]},
        ],
    }
    status_data = {
        "plan_name": name,
        "tasks": {
            "task_1_1": {"status": "pending"},
            "task_2_1": {"status": "pending"},
        },
    }
    (plan_dir / "plan.yml").write_text(yaml.safe_dump(plan_data))
    (plan_dir / "status.json").write_text(json.dumps(status_data))
    for wave_id, task_id in (("1", "task_1_1"), ("2", "task_2_1")):
        wave_dir = plan_dir / f"wave_{wave_id}"
        wave_dir.mkdir(parents=True, exist_ok=True)
        (wave_dir / f"{task_id}_task.md").write_text(f"Spec for {task_id}\n")


def _args(plan_name):
    return SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=False,
    )


def _commit(worktree, filename, content):
    with Repo(str(worktree)) as repo:
        (Path(worktree) / filename).write_text(content)
        repo.index.add([filename])
        repo.index.commit(f"work {filename}")
        return repo.active_branch.name


def _executor(root, plan_name, blocked_task=None, dirty_task=None, fresh_task=None):
    calls = []

    def execute(planner_arg, args_arg, protocol, model, wave_id, task_id,
                model_source="default"):
        calls.append(task_id)
        spec = (
            planner_arg.plans_dir / args_arg.plan / f"wave_{wave_id}"
            / f"{task_id}_task.md"
        ).read_text()
        worktree = create_worktree(str(root), task_id, spec, plan_name=plan_name)
        branch = _commit(worktree, f"{task_id}.txt", "done\n")
        if fresh_task == task_id:
            fresh = create_worktree(
                str(root), f"{task_id}_fresh_abcdef123456", spec, plan_name=plan_name,
            )
            _commit(fresh, "earlier.txt", "earlier attempt\n")
        if dirty_task == task_id:
            (Path(worktree) / "uncommitted.txt").write_text("keep me\n")
        if blocked_task == task_id:
            planner_arg.update_status(args_arg.plan, task_id, "blocked")
            return False
        integration_branch = os.environ["SNODO_PLAN_INTEGRATION_BRANCH"]
        outcome, _conflicts = merge_task_branch(
            str(root), branch, target_ref=integration_branch,
        )
        assert outcome == "merged"
        planner_arg.update_status(args_arg.plan, task_id, "completed")
        return True

    return execute, calls


def _plan_worktree_paths(root, plan_name):
    return [
        identifier for identifier in list_worktrees(str(root))
        if identifier.split("/", 1)[0] == plan_name
    ]


def _head_names(root):
    with Repo(str(root)) as repo:
        return {head.name for head in repo.heads}


def test_finished_two_wave_plan_leaves_no_worktree_and_keeps_all_branches(plan_env):
    planner = PlannerMCP(str(plan_env))
    plan_name = "two-wave-plan"
    _create_two_wave_plan(planner, plan_name)
    _init_git(plan_env)
    execute, calls = _executor(plan_env, plan_name, fresh_task="task_1_1")

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 0

    assert calls == ["task_1_1", "task_2_1"]
    assert _plan_worktree_paths(plan_env, plan_name) == []
    assert not (worktree_dir(str(plan_env)) / plan_name / "integration").exists()
    assert not (worktree_dir(str(plan_env)) / plan_name / "task_1_1").exists()
    assert not (worktree_dir(str(plan_env)) / plan_name / "task_1_1_fresh_abcdef123456").exists()
    assert (plan_env / "task_1_1.txt").read_text() == "done\n"
    assert (plan_env / "task_2_1.txt").read_text() == "done\n"

    heads = _head_names(plan_env)
    assert f"plan/{plan_name}/integration" in heads
    assert any(name.startswith(f"task/{plan_name}/task_1_1/") for name in heads)
    assert any(name.startswith(f"task/{plan_name}/task_2_1/") for name in heads)
    fresh_branch = next(
        name for name in heads if name.startswith(f"task/{plan_name}/task_1_1_fresh_abcdef123456/")
    )
    with Repo(str(plan_env)) as repo:
        assert repo.commit(fresh_branch).message.startswith("work earlier.txt")


def test_blocked_ticket_keeps_every_worktree(plan_env):
    planner = PlannerMCP(str(plan_env))
    plan_name = "blocked-plan"
    _create_two_wave_plan(planner, plan_name)
    _init_git(plan_env)
    execute, _calls = _executor(plan_env, plan_name, blocked_task="task_2_1")

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 1

    assert _plan_worktree_paths(plan_env, plan_name)
    assert (worktree_dir(str(plan_env)) / plan_name / "integration").exists()
    assert (worktree_dir(str(plan_env)) / plan_name / "task_1_1").exists()
    assert (worktree_dir(str(plan_env)) / plan_name / "task_2_1").exists()
    assert f"plan/{plan_name}/integration" in _head_names(plan_env)


def test_worktree_with_uncommitted_file_is_kept_and_named(plan_env, capsys):
    planner = PlannerMCP(str(plan_env))
    plan_name = "dirty-plan"
    _create_two_wave_plan(planner, plan_name)
    _init_git(plan_env)
    execute, _calls = _executor(plan_env, plan_name, dirty_task="task_1_1")

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 0

    dirty = worktree_dir(str(plan_env)) / plan_name / "task_1_1"
    assert dirty.exists()
    assert (dirty / "uncommitted.txt").read_text() == "keep me\n"
    assert not (worktree_dir(str(plan_env)) / plan_name / "integration").exists()
    output = capsys.readouterr().out
    assert f"Keeping worktree {dirty}: uncommitted changes" in output
    assert any(
        name.startswith(f"task/{plan_name}/task_1_1/") for name in _head_names(plan_env)
    )


def test_worktree_with_commits_on_no_branch_is_kept_and_named(plan_env, capsys):
    planner = PlannerMCP(str(plan_env))
    plan_name = "unbranched-plan"
    _create_two_wave_plan(planner, plan_name)
    _init_git(plan_env)
    execute, _calls = _executor(plan_env, plan_name)
    spec = "Spec for task_1_1\n"
    detached = create_worktree(
        str(plan_env), "task_1_1_fresh_deadbeef0000", spec, plan_name=plan_name,
    )
    branch = _commit(detached, "detached.txt", "only here\n")
    with Repo(str(detached)) as repo:
        repo.git.checkout("--detach")
    with Repo(str(plan_env)) as repo:
        repo.git.branch("-D", branch)

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 0

    assert detached.exists()
    assert f"Keeping worktree {detached}: commits on no branch" in capsys.readouterr().out


def test_worktrees_of_another_plan_are_not_touched(plan_env):
    planner = PlannerMCP(str(plan_env))
    plan_name = "finished-plan"
    _create_two_wave_plan(planner, plan_name)
    _init_git(plan_env)
    other = create_worktree(
        str(plan_env), "other_task", "Other plan work", plan_name="other-plan",
    )
    other_branch = _commit(other, "other.txt", "other\n")
    execute, _calls = _executor(plan_env, plan_name)

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 0

    assert other.exists()
    assert "other-plan/other_task" in _plan_worktree_paths(plan_env, "other-plan")
    assert other_branch in _head_names(plan_env)


def test_second_run_of_finished_plan_succeeds_without_leaving_worktrees(plan_env):
    planner = PlannerMCP(str(plan_env))
    plan_name = "rerun-plan"
    _create_two_wave_plan(planner, plan_name)
    _init_git(plan_env)
    execute, calls = _executor(plan_env, plan_name)

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 0
    assert calls == ["task_1_1", "task_2_1"]
    assert _plan_worktree_paths(plan_env, plan_name) == []

    with patch("snodo.cli.commands.plan_run._execute_wave_task", side_effect=execute):
        assert _run_plan(_args(plan_name)) == 0
    assert calls == ["task_1_1", "task_2_1"]
    assert _plan_worktree_paths(plan_env, plan_name) == []
