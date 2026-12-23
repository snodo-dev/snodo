from pathlib import Path

import pytest

from snodo.web.projects import Project, discover_projects, resolve_projects


def make_project(path: Path) -> Path:
    (path / ".snodo").mkdir(parents=True)
    return path


@pytest.fixture(autouse=True)
def isolate_snodo_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SNODO_HOME", str(home / ".snodo"))


def test_cwd_project_precedes_unrelated_saved_project(tmp_path):
    a = make_project(tmp_path / "a")
    b = make_project(tmp_path / "saved" / "b")

    assert resolve_projects([b.parent], a) == [
        Project("a", a.resolve()), Project("b", b.resolve())
    ]


def test_cwd_project_is_not_duplicated(tmp_path):
    a = make_project(tmp_path / "root" / "a")
    b = make_project(tmp_path / "root" / "b")

    assert resolve_projects([a.parent], a) == [
        Project("a", a.resolve()), Project("b", b.resolve())
    ]


def test_cwd_project_precedes_alphabetically_earlier_project(tmp_path):
    a = make_project(tmp_path / "root" / "a")
    b = make_project(tmp_path / "root" / "b")

    assert resolve_projects([a.parent], b) == [
        Project("b", b.resolve()), Project("a", a.resolve())
    ]


def test_cwd_subfolder_resolves_containing_project(tmp_path):
    a = make_project(tmp_path / "a")
    subfolder = a / "nested"
    subfolder.mkdir()
    b = make_project(tmp_path / "saved" / "b")

    assert resolve_projects([b.parent], subfolder) == [
        Project("a", a.resolve()), Project("b", b.resolve())
    ]


def test_cwd_outside_project_preserves_discovery_order(tmp_path):
    root = tmp_path / "root"
    make_project(root / "b")
    make_project(root / "a")
    outside = tmp_path / "outside"
    outside.mkdir()

    assert resolve_projects([root], outside) == discover_projects([root])
    assert [p.name for p in resolve_projects([root], outside)] == ["a", "b"]


def test_cwd_outside_project_without_roots_is_empty(tmp_path):
    assert resolve_projects([], tmp_path) == []
