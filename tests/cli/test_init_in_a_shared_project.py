"""Tests for ``snodo init`` in a project that is already set up.

FILE: tests/cli/test_init_in_a_shared_project.py
"""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from snodo.cli.commands.init_cmd import init_command


def _init_args(*, template="solo", force=False, project_id=None):
    return SimpleNamespace(
        template=template,
        force=force,
        mode=None,
        project_id=project_id,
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


def _clone_with_protocol(tmp_path):
    """Create an origin whose tracked protocol is cloned by a second person."""
    origin = _make_repo(tmp_path / "origin")
    (origin / ".snodo").mkdir()
    protocol = origin / ".snodo" / "protocol.yml"
    protocol.write_text("protocol_id: team_protocol\n", encoding="utf-8")
    (origin / ".gitignore").write_text(".snodo/\n!.snodo/\n.snodo/*\n!.snodo/protocol.yml\n", encoding="utf-8")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-m", "Add tracked snodo protocol")

    clone = tmp_path / "clone"
    _git(tmp_path, "clone", str(origin), str(clone))
    _git(clone, "config", "user.name", "Second Person")
    _git(clone, "config", "user.email", "second@example.com")
    return clone


def _project_json(repo: Path) -> dict:
    return json.loads((repo / ".snodo" / "project.json").read_text(encoding="utf-8"))


def test_init_in_clone_with_tracked_protocol_changes_nothing(
    tmp_path, monkeypatch, capsys
):
    clone = _clone_with_protocol(tmp_path)
    before = _tree(clone)
    monkeypatch.chdir(clone)

    result = init_command(_init_args())

    assert result == 1
    assert _tree(clone) == before
    captured = capsys.readouterr()
    assert "already set up and ready" in captured.err
    assert "snodo start" in captured.err
    assert "snodo run" in captured.err
    assert "--force" in captured.err


def test_init_project_id_in_clone_changes_only_the_id(
    tmp_path, monkeypatch, capsys
):
    clone = _clone_with_protocol(tmp_path)
    protocol = clone / ".snodo" / "protocol.yml"
    before = _tree(clone)
    monkeypatch.chdir(clone)

    result = init_command(_init_args(project_id="person-two-project"))

    assert result == 0
    after = _tree(clone)
    assert protocol.read_bytes() == before[".snodo/protocol.yml"]
    assert set(after) - set(before) == {".snodo/project.json"}
    assert all(after[name] == before[name] for name in before)
    data = _project_json(clone)
    assert data["id"] == "person-two-project"
    assert data["scope"] == "override"
    out = capsys.readouterr().out
    assert "person-two-project" in out
    assert "Protocol left unchanged" in out


def test_init_force_twice_without_remote_keeps_the_same_id(
    tmp_path, monkeypatch, capsys
):
    repo = _make_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)

    assert init_command(_init_args(force=True)) == 0
    first_id = _project_json(repo)["id"]
    assert first_id.startswith("local:")

    assert init_command(_init_args(force=True)) == 0
    second_id = _project_json(repo)["id"]

    assert second_id == first_id
    assert _project_json(repo)["scope"] == "local"


def test_init_force_with_project_id_sets_the_override(
    tmp_path, monkeypatch, capsys
):
    repo = _make_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)

    assert init_command(_init_args(force=True)) == 0
    protocol = repo / ".snodo" / "protocol.yml"
    protocol.write_text("local: custom rules\n", encoding="utf-8")

    assert init_command(
        _init_args(template="solo", force=True, project_id="chosen-project")
    ) == 0

    data = _project_json(repo)
    assert data["id"] == "chosen-project"
    assert data["scope"] == "override"
    assert "local: custom rules" not in protocol.read_text(encoding="utf-8")
    assert "snodo_version" in protocol.read_text(encoding="utf-8")


def test_init_docker_message_names_opencode_cli(tmp_path, monkeypatch, capsys):
    from snodo.coders import opencode_container

    class _NoDocker:
        def is_available(self):
            return False

    monkeypatch.setattr(opencode_container, "OpenCodeContainer", _NoDocker)
    repo = _make_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)

    result = init_command(_init_args())

    assert result == 0
    out = capsys.readouterr().out
    assert "only needed for the opencode container" in out
    assert "opencode-cli" in out
    assert "works without Docker" in out
