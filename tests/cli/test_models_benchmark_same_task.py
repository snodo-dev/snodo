"""Benchmark checkout and execution context regressions."""
import json
import subprocess
from types import SimpleNamespace
from pathlib import Path

import pytest

from snodo.cli.commands.retry_workspace import setup_attempt
from snodo.infrastructure import worktree


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def repository(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    (root / "initial.txt").write_text("base")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    base = git(root, "rev-parse", "HEAD")
    (root / "solution.txt").write_text("solution")
    git(root, "add", ".")
    git(root, "commit", "-m", "solution")
    monkeypatch.setattr(worktree, "_prepare_task_environment", lambda *a, **k: None)
    return root, base


def benchmark_job(root, base, path, monkeypatch):
    job = root / ".snodo" / "jobs" / "j_test"
    job.mkdir(parents=True)
    (job / "task.json").write_text(json.dumps({
        "benchmark": True, "task_id": "ticket", "base": base,
        "base_branch": base, "worktree_path": str(path),
    }))
    monkeypatch.setenv("SNODO_JOB_ID", "j_test")
    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)


def test_benchmark_starts_at_base_and_adds_trial_context(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base, plan_name="benchmark-x")
    benchmark_job(root, base, path, monkeypatch)
    text = "Open an issue first.\nChecks: run tests."
    task = SimpleNamespace(id="ticket", spec=text, root_spec=None, plan_name=None)
    result = setup_attempt(str(root), "ticket", text, task=task,
                           existing_worktree_path=str(path), plan_name="benchmark-x")
    assert git(result, "rev-parse", "HEAD") == base
    assert not (path / "solution.txt").exists()
    assert task.root_spec == text
    assert task.spec.endswith(text)
    context = task.spec[:-len(text)]
    assert "never merged" in context
    assert "Do not open an issue" in context
    assert "outside this machine" in context
    assert "existing solution in other branches" in context
    assert "merge" in context


def test_benchmark_rejects_contaminated_checkout(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base, plan_name="benchmark-x")
    git(path, "merge", "--ff-only", "main")
    benchmark_job(root, base, path, monkeypatch)
    with pytest.raises(ValueError, match="baseline"):
        setup_attempt(str(root), "ticket", "ticket", existing_worktree_path=str(path))


def test_ordinary_attempt_catches_up_to_main(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base)
    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "main")
    result = setup_attempt(str(root), "ticket", "ticket", existing_worktree_path=str(path))
    assert (path / "solution.txt").read_text() == "solution"
    assert git(result, "rev-parse", "HEAD") == git(root, "rev-parse", "main")


def test_job_manager_creates_candidate_from_recorded_base(repository, monkeypatch):
    from snodo.jobs import JobError, JobManager
    from snodo.jobs import runner

    root, base = repository
    (root / ".snodo").mkdir()
    monkeypatch.setattr(runner, "spawn_background", lambda *args: 123456789)
    manager = JobManager(str(root))
    args = {"benchmark": True, "task_id": "ticket", "description": "ticket",
            "base": base, "base_branch": base, "task_plan": "benchmark-x",
            "branch": "benchmark/plan/ticket/abcdef123456"}
    job_id = manager.submit(args)
    path = args["worktree_path"]
    assert git(path, "rev-parse", "HEAD") == base
    assert not (Path(path) / "solution.txt").exists()
    assert manager._load_task(manager.jobs_dir / job_id)["description"] == "ticket"
    with pytest.raises(JobError, match="pinned baseline"):
        manager.submit({**args, "base_branch": git(root, "rev-parse", "main")})


def test_benchmark_rejects_divergent_launch_pin(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base, plan_name="benchmark-x")
    benchmark_job(root, base, path, monkeypatch)
    monkeypatch.setenv("SNODO_BASE_BRANCH", git(root, "rev-parse", "main"))
    with pytest.raises(ValueError, match="pinned baseline"):
        setup_attempt(str(root), "ticket", "ticket", existing_worktree_path=str(path))


def test_environment_setup_cannot_merge_newer_branch(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base, plan_name="benchmark-x")
    benchmark_job(root, base, path, monkeypatch)
    monkeypatch.setattr(worktree, "_prepare_task_environment", lambda *a, **k: git(path, "merge", "--ff-only", "main"))
    with pytest.raises(ValueError, match="baseline"):
        setup_attempt(str(root), "ticket", "ticket", existing_worktree_path=str(path))
