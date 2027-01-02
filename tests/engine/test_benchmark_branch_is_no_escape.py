"""Benchmark refs are ignored without hiding unrelated external ref changes."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from snodo.core.interfaces import Task
from snodo.engine.nodes.executor import ExecutorMixin
from snodo.tools.git import GitMCP


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


class Detector(ExecutorMixin):
    def _task_branch_prefix(self):
        return "task"


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    (root / "base.txt").write_text("base")
    git(root, "add", ".")
    git(root, "commit", "-m", "initial")
    external = tmp_path / "external"
    git(root, "worktree", "add", "-b", "operator", str(external))
    mcp = GitMCP(str(root))
    yield root, external, mcp
    mcp.repo.close()


def detect(mcp, before):
    return Detector()._escaped_repo_commit(mcp, before, Task(id="task", spec=""))


def commit(root):
    (root / "change.txt").write_text("work")
    git(root, "add", "change.txt")
    git(root, "commit", "-m", "work")


def test_created_benchmark_branch_is_ignored(repository, tmp_path):
    root, _, mcp = repository
    before = Detector()._repo_ref_snapshot(mcp)
    git(root, "worktree", "add", "-b", "benchmark/p/t/012345abcdef", str(tmp_path / "bench"))
    assert detect(mcp, before) is None


def test_benchmark_coder_commit_and_branch_deletion_are_ignored(repository, tmp_path):
    root, _, mcp = repository
    bench = tmp_path / "bench"
    branch = "benchmark/p/t/012345abcdef"
    git(root, "worktree", "add", "-b", branch, str(bench))
    before = Detector()._repo_ref_snapshot(mcp)
    commit(bench)
    assert detect(mcp, before) is None
    git(root, "worktree", "remove", str(bench))
    git(root, "branch", "-D", branch)
    assert detect(mcp, before) is None


@pytest.mark.parametrize("branch", ["benchmark/p/t/012345abcde", "benchmark/p/t/012345abcdeg", "benchmark/p/t/012345abcdef/extra", "benchmark/p/012345abcdef"])
def test_similar_branch_is_not_ignored(repository, branch):
    root, external, mcp = repository
    before = Detector()._repo_ref_snapshot(mcp)
    git(root, "branch", branch)
    assert f"ref '{branch}'" in detect(mcp, before)


def test_unrelated_ref_change_is_still_reported(repository):
    root, external, mcp = repository
    before = Detector()._repo_ref_snapshot(mcp)
    git(root, "branch", "benchmark/p/t/012345abcdef")
    commit(external)
    assert "ref 'operator'" in detect(mcp, before)


def test_dispatched_branch_is_ignored_by_guard(repository, monkeypatch):
    from snodo.cli.commands.models_benchmark import models_benchmark_run_command

    root, _, mcp = repository
    baseline = root / ".snodo" / "baselines" / "p" / "t"
    baseline.mkdir(parents=True)
    (baseline / "baseline.json").write_text(json.dumps({"schema": "snodo.task-baseline.v1", "change_size": {"base_sha": "base"}}))
    monkeypatch.setattr("snodo.cli.commands.models_benchmark.resolve_project_root", lambda: str(root))
    monkeypatch.setattr("snodo.cli.commands.models_benchmark._task_spec", lambda *args: "spec")
    monkeypatch.setattr("snodo.cli.commands.models_benchmark_notice.print_benchmark_notice", lambda *args: None)
    monkeypatch.setattr("snodo.cli.commands.plan_compare.compare_models_command", lambda args: 0)
    before = Detector()._repo_ref_snapshot(mcp)
    submitted = {}

    class Manager:
        def __init__(self, root):
            pass

        def submit(self, args):
            submitted.update(args)
            git(root, "branch", args["branch"])
            return "job"

        def wait_for(self, job):
            return {"status": "completed"}

    monkeypatch.setattr("snodo.jobs.JobManager", Manager)
    assert models_benchmark_run_command(SimpleNamespace(plan="p", task="t", model="model")) == 0
    assert submitted["branch"].startswith("benchmark/p/t/")
    assert detect(mcp, before) is None
