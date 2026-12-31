"""Tests for ``snodo init`` inside a git repository's subfolder.

FILE: tests/cli/test_init_in_subfolder.py
"""

import subprocess
from pathlib import Path
from types import SimpleNamespace

from snodo.cli.commands.init_cmd import init_command


def _init_args(*, force=False):
    return SimpleNamespace(
        template="solo",
        force=force,
        mode=None,
        project_id=None,
        force_keygen=False,
        yes=True,
        no_input=False,
        test_command=None,
        delivery=None,
    )


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _make_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.name", "Test Person")
    _git(path, "config", "user.email", "test@example.com")
    (path / "README.md").write_text("# Test\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-m", "Initial commit")
    return path


def _tree(path: Path) -> dict:
    return {
        str(item.relative_to(path)): item.read_bytes() if item.is_file() else None
        for item in sorted(path.rglob("*"))
        if ".git" not in item.relative_to(path).parts
    }


def test_init_in_subfolder_names_top_folder_and_creates_nothing(
    tmp_path, monkeypatch, capsys
):
    repo = _make_repo(tmp_path / "repo")
    subfolder = repo / "modules" / "score"
    subfolder.mkdir(parents=True)
    before = _tree(repo)
    monkeypatch.chdir(subfolder)

    result = init_command(_init_args())

    assert result == 1
    err = capsys.readouterr().err
    assert str(repo.resolve()) in err
    assert "top folder" in err
    assert "Snodo is set up there" in err
    assert "modules" in err
    assert "protocol.yml" in err
    assert not (subfolder / ".snodo").exists()
    assert not (repo / ".snodo").exists()
    assert _tree(repo) == before


def test_init_force_in_subfolder_refused_leaves_existing_snodo_untouched(
    tmp_path, monkeypatch, capsys
):
    repo = _make_repo(tmp_path / "repo")
    subfolder = repo / "modules" / "score"
    subfolder.mkdir(parents=True)
    existing = subfolder / ".snodo"
    existing.mkdir()
    marker = existing / "protocol.yml"
    marker.write_text("keep: me\n", encoding="utf-8")
    before = _tree(repo)
    monkeypatch.chdir(subfolder)

    result = init_command(_init_args(force=True))

    assert result == 1
    err = capsys.readouterr().err
    assert str(repo.resolve()) in err
    assert "top folder" in err
    assert "Snodo is set up there" in err
    assert marker.read_text(encoding="utf-8") == "keep: me\n"
    assert sorted(p.name for p in existing.iterdir()) == ["protocol.yml"]
    assert not (repo / ".snodo").exists()
    assert _tree(repo) == before


def test_init_in_top_folder_works(tmp_path, monkeypatch, capsys):
    repo = _make_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)

    result = init_command(_init_args())

    assert result == 0
    assert (repo / ".snodo" / "protocol.yml").exists()
    assert "Snodo initialized successfully!" in capsys.readouterr().out


def test_init_in_folder_without_git_still_refused(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.chdir(folder)

    result = init_command(_init_args())

    assert result == 1
    assert "snodo requires a git repository" in capsys.readouterr().err
    assert not (folder / ".snodo").exists()


def test_init_in_linked_worktree_works(tmp_path, monkeypatch, capsys):
    repo = _make_repo(tmp_path / "repo")
    worktree = tmp_path / "linked-worktree"
    _git(repo, "worktree", "add", "-b", "linked", str(worktree))
    monkeypatch.chdir(worktree)

    result = init_command(_init_args())

    assert result == 0
    assert (worktree / ".snodo" / "protocol.yml").exists()
    assert not (repo / ".snodo").exists()
    assert "Snodo initialized successfully!" in capsys.readouterr().out
