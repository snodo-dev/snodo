"""Benchmark checkout and execution context regressions."""
import subprocess
from types import SimpleNamespace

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


def test_benchmark_starts_at_base_and_adds_trial_context(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base, plan_name="benchmark-x")
    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)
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
    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)
    with pytest.raises(ValueError, match="baseline"):
        setup_attempt(str(root), "ticket", "ticket", existing_worktree_path=str(path))


def test_ordinary_attempt_catches_up_to_main(repository, monkeypatch):
    root, base = repository
    path = worktree.create_worktree(str(root), "ticket", "ticket", base=base)
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    monkeypatch.setenv("SNODO_BASE_BRANCH", "main")
    result = setup_attempt(str(root), "ticket", "ticket", existing_worktree_path=str(path))
    assert (path / "solution.txt").read_text() == "solution"
    assert git(result, "rev-parse", "HEAD") == git(root, "rev-parse", "main")
