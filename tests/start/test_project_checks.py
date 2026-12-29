import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from snodo.start.project_checks import check_folder


@pytest.fixture
def git_env(tmp_path, monkeypatch):
    """Isolate git's global settings and identity variables for a test."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


def run_git(cwd, *args, check=True):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
    )


def make_repo(path, *, commit=True, name="Test Person", email="test@example.com"):
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", "main")
    if name is not None:
        run_git(path, "config", "user.name", name)
    if email is not None:
        run_git(path, "config", "user.email", email)
    if commit:
        (path / "README.md").write_text("# Test\n", encoding="utf-8")
        run_git(path, "add", "-A")
        run_git(path, "commit", "-m", "Initial commit")
    return path


def test_ready_repository(git_env, tmp_path):
    repo = make_repo(
        tmp_path / "ready",
        name="Private Person",
        email="private@example.com",
    )
    before_head = run_git(repo, "rev-parse", "HEAD").stdout

    checks = check_folder(repo)

    assert [check.sentence for check in checks] == [
        "Git is installed.",
        "Git knows your name and email.",
        "This folder is a git repository.",
        "This repository has a first commit.",
        "This repository is on a branch.",
    ]
    assert all(check.ok for check in checks)
    assert all(check.commands == () for check in checks)
    assert "Private Person" not in repr(checks)
    assert "private@example.com" not in repr(checks)
    assert run_git(repo, "rev-parse", "HEAD").stdout == before_head


def test_git_not_installed(git_env, tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo")
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))

    checks = check_folder(repo)

    assert len(checks) == 1
    check = checks[0]
    assert check.ok is False
    assert check.sentence == "Git is not installed."
    assert check.commands
    assert "install" in " ".join(check.commands)
    assert "git" in " ".join(check.commands)


def test_no_name(git_env, tmp_path):
    repo = make_repo(tmp_path / "repo", email="kept@example.com")
    run_git(repo, "config", "--unset", "user.name")

    checks = check_folder(repo)

    identity = checks[1]
    assert identity.ok is False
    assert identity.sentence == "Git does not know your name."
    assert identity.commands == ('git config --global user.name "Your Name"',)
    assert "kept@example.com" not in repr(checks)
    assert run_git(repo, "config", "--get", "user.name", check=False).returncode != 0


@pytest.mark.parametrize("source", ["global", "repository", "environment"])
def test_identity_can_come_from_global_repository_or_environment(
    git_env, tmp_path, monkeypatch, source
):
    repo = make_repo(tmp_path / source, commit=False, name=None, email=None)
    if source == "global":
        run_git(repo, "config", "--global", "user.name", "Global Person")
        run_git(repo, "config", "--global", "user.email", "global@example.com")
    elif source == "repository":
        run_git(repo, "config", "user.name", "Local Person")
        run_git(repo, "config", "user.email", "local@example.com")
    else:
        monkeypatch.setenv("GIT_AUTHOR_NAME", "Env Person")
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", "env@example.com")

    checks = check_folder(repo)

    identity = checks[1]
    assert identity.ok is True
    assert identity.sentence == "Git knows your name and email."
    assert identity.commands == ()
    for value in (
        "Global Person",
        "global@example.com",
        "Local Person",
        "local@example.com",
        "Env Person",
        "env@example.com",
    ):
        assert value not in repr(checks)


def test_no_repository(git_env, tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()

    checks = check_folder(folder)

    assert [check.sentence for check in checks] == [
        "Git is installed.",
        "Git does not know your name and email.",
        "This folder is not a git repository.",
    ]
    repo_check = checks[2]
    assert repo_check.ok is False
    assert repo_check.sentence == "This folder is not a git repository."
    assert repo_check.commands == ("git init -b main",)
    assert not (folder / ".git").exists()


def test_no_commit(git_env, tmp_path):
    repo = make_repo(tmp_path / "empty", commit=False)

    checks = check_folder(repo)

    assert len(checks) == 5
    assert all(check.ok for check in checks[:3])
    commit = checks[3]
    assert commit.ok is False
    assert commit.sentence == "This repository has no commits yet."
    assert commit.commands == ("git add -A", 'git commit -m "Initial commit"')
    assert checks[4].ok is True


def test_detached_head(git_env, tmp_path):
    repo = make_repo(tmp_path / "detached")
    run_git(repo, "checkout", "--detach", "HEAD")

    checks = check_folder(repo)

    assert len(checks) == 5
    assert all(check.ok for check in checks[:4])
    branch = checks[4]
    assert branch.ok is False
    assert branch.sentence == "This repository is not on a branch (detached HEAD)."
    assert branch.commands == ("git switch -c work",)


def test_folder_does_not_exist(git_env, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Env Person")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "env@example.com")
    missing = tmp_path / "new-project"

    checks = check_folder(missing)

    assert [check.sentence for check in checks] == [
        "Git is installed.",
        "Git knows your name and email.",
    ]
    assert all(check.ok for check in checks)
    assert not missing.exists()


def test_home_folder_refused(git_env):
    checks = check_folder(Path.home())

    assert len(checks) == 1
    check = checks[0]
    assert check.ok is False
    assert check.sentence == (
        "Cannot initialise a Snodo project at your home directory. "
        "Create a project directory first."
    )
    assert check.commands == ("mkdir ~/my-project", "cd ~/my-project")


def test_system_folder_refused(git_env):
    checks = check_folder(Path("/"))

    assert len(checks) == 1
    check = checks[0]
    assert check.ok is False
    assert check.sentence == (
        "Cannot initialise a Snodo project at system root directory. "
        "Create a project directory first."
    )
    assert check.commands == ("mkdir ~/my-project", "cd ~/my-project")


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable script")
def test_hanging_git_command_is_stopped(git_env, tmp_path, monkeypatch):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_git = fake_bin / "git"
    fake_git.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    fake_git.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr("snodo.start.project_checks.GIT_TIMEOUT_SECONDS", 0.2)

    started = time.monotonic()
    checks = check_folder(tmp_path / "new-project")
    elapsed = time.monotonic() - started

    assert elapsed < 5
    assert len(checks) == 2
    assert checks[1].ok is False
