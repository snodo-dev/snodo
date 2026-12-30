"""Retry catches an existing task branch up with the plan or base branch."""

import json
from pathlib import Path

import pytest
from git import Repo

from snodo.cli.commands.retry_workspace import setup_attempt
from snodo.cli.commands.task_diff import task_diff
from snodo.core.interfaces import Task
from snodo.infrastructure import worktree


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    with Repo.init(root, initial_branch="main") as repo:
        with repo.config_writer() as config:
            config.set_value("user", "name", "Test")
            config.set_value("user", "email", "test@example.org")
        (root / "base.txt").write_text("base\n")
        repo.index.add(["base.txt"])
        repo.index.commit("base")
    monkeypatch.setattr(worktree, "_prepare_task_environment", lambda *a: None)
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    return str(root)


def _write_plan(project, plan="example", task_id="1.1_feature", base="main",
                branch=None):
    status_path = Path(project) / ".snodo" / "plans" / plan / "status.json"
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(json.dumps({
        "tasks": {task_id: {"status": "blocked"}},
        "integration": {
            "branch": branch or f"plan/{plan}/integration",
            "base_sha": "0" * 40,
            "base_branch": base,
        },
    }))


def _create_integration(project, plan="example"):
    with Repo(project) as repo:
        branch = f"plan/{plan}/integration"
        if branch not in repo.heads:
            repo.create_head(branch, repo.heads["main"].commit)
        return branch


def _commit_file(repo, name, content, message):
    path = Path(repo.working_tree_dir) / name
    path.write_text(content)
    repo.index.add([name])
    return repo.index.commit(message).hexsha


def _add_task_work(path, name="task.txt", content="task work\n"):
    with Repo(path) as repo:
        sha = _commit_file(repo, name, content, "earlier task work")
        return repo.active_branch.name, sha


def _add_plan_commit(project, plan="example", name="plan_update.txt",
                     content="plan work\n"):
    branch = _create_integration(project, plan)
    with Repo(project) as repo:
        repo.git.checkout(branch)
        _commit_file(repo, name, content, "plan branch advanced")
        _commit_file(repo, "plan_update_2.txt", "more plan work\n", "plan branch advanced again")
        sha = repo.head.commit.hexsha
        repo.git.checkout("main")
    return branch, sha


def test_repeat_merges_plan_branch_before_coder_starts(project, capsys):
    _write_plan(project)
    _create_integration(project)
    task = Task(id="1.1_feature", spec="implement feature", plan_name="example")
    path = setup_attempt(
        project, task.id, task.spec, plan_name="example", task=task,
    )
    _add_task_work(path)
    _branch, plan_sha = _add_plan_commit(project)
    capsys.readouterr()

    repeated = setup_attempt(
        project, task.id, task.spec, plan_name="example", task=task,
    )
    out = capsys.readouterr().out
    assert repeated == path
    with Repo(repeated) as repo:
        assert (Path(repeated) / "plan_update.txt").read_text() == "plan work\n"
        assert repo.commit(plan_sha).hexsha == plan_sha
        assert repo.head.commit.hexsha != plan_sha
        assert len(repo.head.commit.parents) == 2
        assert (Path(repeated) / "task.txt").read_text() == "task work\n"
        state = json.loads((Path(project) / ".snodo" / "tasks" / task.id / "state.json").read_text())
        assert state["starting_revision"] == repo.head.commit.hexsha
    assert "Merged 2 commits" in out


def test_repeat_with_nothing_new_creates_no_merge_commit(project, capsys):
    _write_plan(project)
    _create_integration(project)
    path = setup_attempt(project, "1.1_feature", "implement feature", plan_name="example")
    _add_task_work(path)
    _add_plan_commit(project)
    setup_attempt(project, "1.1_feature", "implement feature", plan_name="example")
    with Repo(path) as repo:
        before = repo.head.commit.hexsha
        count = len(list(repo.iter_commits()))
    capsys.readouterr()

    assert setup_attempt(project, "1.1_feature", "implement feature", plan_name="example") == path
    out = capsys.readouterr().out
    with Repo(path) as repo:
        assert repo.head.commit.hexsha == before
        assert len(list(repo.iter_commits())) == count
    assert out == ""


def test_repeat_keeps_uncommitted_earlier_work(project):
    _write_plan(project)
    _create_integration(project)
    path = setup_attempt(project, "1.1_feature", "implement feature", plan_name="example")
    (Path(path) / "dirty.txt").write_text("uncommitted earlier work\n")
    _add_plan_commit(project)

    repeated = setup_attempt(project, "1.1_feature", "implement feature", plan_name="example")
    assert repeated == path
    assert (Path(repeated) / "dirty.txt").read_text() == "uncommitted earlier work\n"
    with Repo(repeated) as repo:
        assert not repo.is_dirty(untracked_files=True)
        assert "dirty.txt" in repo.git.ls_tree("--name-only", "-r", "HEAD").splitlines()
        assert (Path(repeated) / "plan_update.txt").exists()


def test_conflict_starts_fresh_and_names_old_branch(project, capsys):
    _write_plan(project)
    _create_integration(project)
    task = Task(id="1.1_feature", spec="implement feature", plan_name="example")
    path = setup_attempt(
        project, task.id, task.spec, plan_name="example", task=task,
    )
    old_branch, old_sha = _add_task_work(path, name="shared.txt", content="task version\n")
    branch = _create_integration(project)
    with Repo(project) as repo:
        repo.git.checkout(branch)
        _commit_file(repo, "shared.txt", "plan version\n", "conflicting plan change")
        plan_sha = repo.head.commit.hexsha
        repo.git.checkout("main")
    capsys.readouterr()

    fresh = setup_attempt(
        project, task.id, task.spec, plan_name="example", task=task,
    )
    out = capsys.readouterr().out
    assert fresh != path
    assert Path(fresh).exists()
    assert Path(path).exists()
    assert "conflict" in out.lower()
    assert old_branch in out
    assert old_branch in task.spec
    assert path in task.spec
    with Repo(fresh) as repo:
        assert repo.head.commit.hexsha == plan_sha
        assert (Path(fresh) / "shared.txt").read_text() == "plan version\n"
        assert repo.active_branch.name != old_branch
    with Repo(project) as repo:
        assert repo.heads[old_branch].commit.hexsha == old_sha
    with Repo(path) as repo:
        assert repo.head.commit.hexsha == old_sha
        assert (Path(path) / "shared.txt").read_text() == "task version\n"


def test_fixed_commit_base_does_not_move(project, capsys):
    with Repo(project) as repo:
        repo.create_head("release", repo.head.commit)
        repo.git.checkout("release")
        release_sha = _commit_file(repo, "release.txt", "release\n", "release")
        repo.git.checkout("main")
    _write_plan(project, base=release_sha)
    _create_integration(project)
    path = setup_attempt(
        project, "1.1_feature", "implement feature", plan_name="example",
    )
    with Repo(path) as repo:
        assert repo.head.commit.hexsha == release_sha
    _add_plan_commit(project)
    capsys.readouterr()

    repeated = setup_attempt(
        project, "1.1_feature", "implement feature", plan_name="example",
    )
    out = capsys.readouterr().out
    assert repeated == path
    with Repo(path) as repo:
        assert repo.head.commit.hexsha == release_sha
    assert out == ""
    with Repo(project) as repo:
        assert repo.heads["release"].commit.hexsha == release_sha


def test_task_without_plan_merges_base_branch(project, capsys):
    path = setup_attempt(project, "task_abc", "implement feature")
    _add_task_work(path)
    with Repo(project) as repo:
        _commit_file(repo, "main_update.txt", "main work\n", "main advanced")
    capsys.readouterr()

    repeated = setup_attempt(project, "task_abc", "implement feature")
    out = capsys.readouterr().out
    assert repeated == path
    with Repo(path) as repo:
        assert (Path(repeated) / "main_update.txt").read_text() == "main work\n"
        assert (Path(repeated) / "task.txt").read_text() == "task work\n"
    assert "Merged 1 commit" in out


def test_task_diff_lists_only_task_files_after_merge(project):
    _write_plan(project)
    _create_integration(project)
    path = setup_attempt(project, "1.1_feature", "implement feature", plan_name="example")
    branch, _sha = _add_task_work(path)
    _add_plan_commit(project)
    setup_attempt(project, "1.1_feature", "implement feature", plan_name="example")

    payload = task_diff(
        project, "1.1_feature", {"branch": branch}, {"validator_results": []}, 0,
    )
    assert payload["message"] is None
    assert "task.txt" in payload["patch"]
    assert "plan_update.txt" not in payload["patch"]
    assert "plan_update_2.txt" not in payload["patch"]
