"""Tests for project readiness checks printed at the end of ``snodo init``.

FILE: tests/cli/test_init_early_checks.py
"""

import subprocess
from types import SimpleNamespace

import pytest

from snodo.cli.commands.init_cmd import init_command


def _init_args():
    return SimpleNamespace(
        template="solo",
        force=False,
        mode=None,
        project_id=None,
        force_keygen=False,
        yes=True,
        no_input=False,
        test_command=None,
        delivery=None,
    )


def _run_git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _make_repo(path, *, commit=True, name="Test Person", email="test@example.com"):
    path.mkdir(parents=True, exist_ok=True)
    _run_git(path, "init", "-b", "main")
    if name is not None:
        _run_git(path, "config", "user.name", name)
    if email is not None:
        _run_git(path, "config", "user.email", email)
    if commit:
        (path / "README.md").write_text("# Test\n", encoding="utf-8")
        _run_git(path, "add", "-A")
        _run_git(path, "commit", "-m", "Initial commit")
    return path


@pytest.fixture
def clean_git_identity(tmp_path, monkeypatch):
    """Keep the test independent of the machine's git identity settings."""
    empty_config = tmp_path / "empty-gitconfig"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
    ):
        monkeypatch.delenv(variable, raising=False)


def test_init_shows_no_commit_check(
    tmp_path, monkeypatch, capsys, clean_git_identity
):
    repo = _make_repo(tmp_path / "no-commit", commit=False)
    # Without an identity init cannot make its .gitignore commit, so HEAD is
    # still unborn when the closing notice is printed. useConfigOnly stops git
    # from inventing an identity from the machine's user and hostname.
    _run_git(repo, "config", "--unset", "user.name")
    _run_git(repo, "config", "--unset", "user.email")
    _run_git(repo, "config", "user.useConfigOnly", "true")
    monkeypatch.chdir(repo)

    result = init_command(_init_args())
    out = capsys.readouterr().out

    assert result == 0
    assert "Snodo initialized successfully!" in out
    assert "This repository has no commits yet." in out
    assert "git add -A" in out
    assert 'git commit -m "Initial commit"' in out
    assert "snodo start" in out


def test_init_shows_missing_git_name_check(
    tmp_path, monkeypatch, capsys, clean_git_identity
):
    repo = _make_repo(tmp_path / "no-name", commit=True)
    _run_git(repo, "config", "--unset", "user.name")
    monkeypatch.chdir(repo)

    result = init_command(_init_args())
    out = capsys.readouterr().out

    assert result == 0
    assert "Snodo initialized successfully!" in out
    assert "Git does not know your name." in out
    assert 'git config --global user.name "Your Name"' in out
    assert "This repository has no commits yet." not in out
    assert "snodo start" in out


def test_init_adds_nothing_when_project_is_ready(
    tmp_path, monkeypatch, capsys, clean_git_identity
):
    repo = _make_repo(tmp_path / "ready", commit=True)
    monkeypatch.chdir(repo)

    result = init_command(_init_args())
    out = capsys.readouterr().out

    assert result == 0
    assert "Snodo initialized successfully!" in out
    assert "Before your first run:" not in out
    assert "Git does not know" not in out
    assert "This repository has no commits yet." not in out
    assert "snodo start" in out
