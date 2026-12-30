"""Project-context walk asks git once and does not list files.

These tests count calls and compare the rendered tree; none measures wall time.
"""

import subprocess

import pytest

from snodo.compiler.models import Mode, Protocol, Validator
from snodo.engine.loop import GraphBuilder
from snodo.tools.workspace import PathValidationError, WorkspaceMCP


def _make_protocol():
    return Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="producer", name="Producer", tools=[], validators=[])],
        validators=[
            Validator(
                validator_id="v1",
                validator_type="security",
                evaluation_phase="pre_execute",
            )
        ],
        initial_mode="producer",
    )


def _builder():
    return GraphBuilder(_make_protocol())


def _init_repo(root, *, commit=True):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=root, check=True)
    if not commit:
        return
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)


def _large_project(root):
    """300 files in 40 folders, tracked by git."""
    for index in range(40):
        folder = root / f"folder_{index:02d}"
        folder.mkdir()
        count = 8 if index < 20 else 7
        for file_index in range(count):
            (folder / f"file_{file_index:02d}.py").write_text("pass\n")
    (root / "pyproject.toml").write_text('[project]\nname = "large"\n')
    _init_repo(root)


def _count_git_reads(monkeypatch):
    calls = []
    original = WorkspaceMCP._read_git_paths

    def counting(self):
        calls.append(self)
        return original(self)

    monkeypatch.setattr(WorkspaceMCP, "_read_git_paths", counting)
    return calls


def test_project_context_asks_git_once_for_300_files_in_40_folders(
    monkeypatch, tmp_path
):
    _large_project(tmp_path)
    calls = _count_git_reads(monkeypatch)
    workspace = WorkspaceMCP(str(tmp_path))

    context = _builder()._collect_project_context(workspace)

    assert len(calls) == 1
    assert context["structure"]


def test_outside_a_held_view_each_public_read_asks_git_afresh(
    monkeypatch, tmp_path
):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("pass\n")
    _init_repo(tmp_path)
    calls = _count_git_reads(monkeypatch)
    workspace = WorkspaceMCP(str(tmp_path))

    workspace.list_files(".")
    workspace.list_files("src")

    assert len(calls) == 2


def test_build_dir_tree_never_lists_a_file(monkeypatch, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("pass\n")
    (tmp_path / "README.md").write_text("# readme\n")
    _init_repo(tmp_path)
    workspace = WorkspaceMCP(str(tmp_path))
    original = workspace.list_files
    listed = []

    def recording(*args, **kwargs):
        listed.append(args[0] if args else kwargs.get("directory", "."))
        return original(*args, **kwargs)

    monkeypatch.setattr(workspace, "list_files", recording)

    tree = GraphBuilder._build_dir_tree(workspace)

    assert "src/" in tree
    assert "README.md" in tree
    assert "README.md" not in listed
    assert "src/app.py" not in listed
    assert "." in listed
    assert "src" in listed


def test_build_dir_tree_stops_once_200_lines_are_kept(monkeypatch, tmp_path):
    for index in range(250):
        (tmp_path / f"f_{index:03d}.txt").write_text("x\n")
    late_dir = tmp_path / "zzz_late"
    late_dir.mkdir()
    (late_dir / "late.txt").write_text("x\n")
    _init_repo(tmp_path)
    workspace = WorkspaceMCP(str(tmp_path))
    original = workspace.list_files
    listed = []

    def recording(*args, **kwargs):
        listed.append(args[0] if args else kwargs.get("directory", "."))
        return original(*args, **kwargs)

    monkeypatch.setattr(workspace, "list_files", recording)

    tree = GraphBuilder._build_dir_tree(workspace)
    lines = tree.splitlines()

    assert len(lines) == 200
    assert listed == ["."]
    assert "zzz_late/" not in tree


def test_build_dir_tree_text_matches_simple_walk(tmp_path):
    (tmp_path / "src" / "nested").mkdir(parents=True)
    (tmp_path / "README.md").write_text("# readme\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "small"\n')
    (tmp_path / "src" / "app.py").write_text("pass\n")
    (tmp_path / "src" / "nested" / "deep.py").write_text("pass\n")
    hidden = tmp_path / ".hidden"
    hidden.mkdir()
    (hidden / "secret.txt").write_text("hidden\n")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "app.pyc").write_text("bytecode\n")
    (tmp_path / ".gitignore").write_text("ignored/\n")
    ignored = tmp_path / "ignored"
    ignored.mkdir()
    (ignored / "out.txt").write_text("generated\n")
    _init_repo(tmp_path)
    workspace = WorkspaceMCP(str(tmp_path))

    tree = GraphBuilder._build_dir_tree(workspace)

    assert tree == "\n".join(
        [
            "README.md",
            "pyproject.toml",
            "src/",
            "  app.py",
            "  nested/",
            "    deep.py",
        ]
    )


def test_project_without_git_still_builds_context(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("pass\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "plain"\n')
    workspace = WorkspaceMCP(str(tmp_path))

    context = _builder()._collect_project_context(workspace)

    assert context["language"] == "python"
    assert "src/" in context["structure"]
    assert "  app.py" in context["structure"]
    assert "pyproject.toml" in context["config_files"]


def test_refused_path_inside_held_declaration_view(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("pass\n")
    (tmp_path / ".gitignore").write_text("dist/\n")
    _init_repo(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "bundle.css").write_text("body{}\n")
    workspace = WorkspaceMCP(str(tmp_path))

    with workspace.declaration_scope():
        with pytest.raises(PathValidationError, match="derived build output"):
            workspace.read_file("dist/bundle.css")
        with pytest.raises(PathValidationError, match="version-control bookkeeping"):
            workspace.read_file(".git/config")
        assert workspace.read_file("src/app.py") == "pass\n"
