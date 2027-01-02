"""The init notice describes the repository after setup has finished."""

import subprocess
from types import SimpleNamespace

import pytest

from snodo.cli.commands import init_cmd


def git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    path = tmp_path / "project"
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "Test Person")
    git(path, "config", "user.email", "test@example.com")
    monkeypatch.chdir(path)
    return path


def init():
    return init_cmd.init_command(SimpleNamespace(
        template="solo", force=False, mode=None, project_id=None,
        force_keygen=False, yes=True, no_input=False, test_command=None,
        delivery=None,
    ))


def assert_snodo_first_commit_notice(out):
    assert "Your files and the protocol have not been committed yet." in out
    assert "This repository has no commits yet." not in out
    assert "git add -A" in out
    assert 'git commit -m "Initial commit"' in out


def assert_existing_commit_notice(out):
    assert "Your files and the protocol have uncommitted changes." in out
    assert "This repository has no commits yet." not in out
    assert "git add -A" in out
    assert 'git commit -m "Initial commit"' not in out
    assert 'git commit -m "Commit project files"' in out


def test_init_creates_first_commit_but_leaves_project_files(repo, capsys):
    (repo / "work.txt").write_text("work\n")
    assert init() == 0
    assert_snodo_first_commit_notice(capsys.readouterr().out)
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    assert git(repo, "show", "--format=", "--name-only", "HEAD") == ".gitignore"
    assert "work.txt" in git(repo, "status", "--porcelain")
    assert "?? .snodo/" in git(repo, "status", "--porcelain")


def test_init_with_existing_commit_and_open_files(repo, capsys):
    (repo / "work.txt").write_text("original\n")
    git(repo, "add", "work.txt")
    git(repo, "commit", "-m", "Person's commit")
    (repo / "work.txt").write_text("changed\n")
    assert init() == 0
    assert_existing_commit_notice(capsys.readouterr().out)
    assert git(repo, "rev-list", "--count", "HEAD") == "2"
    assert "work.txt" in git(repo, "status", "--porcelain")


def test_no_notice_when_everything_is_committed_during_init(repo, monkeypatch, capsys):
    (repo / "work.txt").write_text("work\n")
    original = init_cmd._pick_mode

    def commit_before_notice(*args):
        mode = original(*args)
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "Project files")
        return mode

    monkeypatch.setattr(init_cmd, "_pick_mode", commit_before_notice)
    assert init() == 0
    out = capsys.readouterr().out
    assert git(repo, "status", "--porcelain") == ""
    assert "Before your first run:" not in out
    assert "git add -A" not in out


def test_no_dirty_notice_for_protocol_alone(repo, capsys):
    (repo / "work.txt").write_text("work\n")
    git(repo, "add", "work.txt")
    git(repo, "commit", "-m", "Person's commit")
    assert init() == 0
    out = capsys.readouterr().out
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == "?? .snodo/protocol.yml"
    assert "Before your first run:" not in out
