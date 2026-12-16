from pathlib import Path

import pytest

from snodo.web.projects import (
    Project, ProjectResolutionError, discover_projects, resolve_explicit_projects,
    resolve_projects, split_project_paths,
)


def make_project(path: Path) -> Path:
    (path / ".snodo").mkdir(parents=True)
    return path


def test_discover_projects_returns_sorted_projects_and_ignores_unmarked(tmp_path):
    root = tmp_path / "root"
    make_project(root / "zeta")
    make_project(root / "alpha")
    (root / "ordinary").mkdir()

    projects = discover_projects([root])

    assert [project.name for project in projects] == ["alpha", "zeta"]
    assert all(project.path.is_absolute() for project in projects)


def test_discovery_does_not_search_inside_a_project(tmp_path):
    root = make_project(tmp_path / "outer")
    make_project(root / "nested")

    assert [p.name for p in discover_projects([tmp_path])] == ["outer"]


def test_discovery_skips_hidden_and_excluded_directories(tmp_path):
    root = tmp_path / "root"
    make_project(root / ".hidden" / "secret")
    make_project(root / "node_modules" / "dependency")
    make_project(root / "visible")

    assert [p.name for p in discover_projects([root])] == ["visible"]


def test_missing_root_and_duplicate_roots_are_safe(tmp_path):
    project = make_project(tmp_path / "root" / "app")

    results = discover_projects([tmp_path / "missing", tmp_path, project.parent])

    assert len(results) == 1
    assert results[0].path == project.resolve()


def test_resolve_projects_uses_cwd_only_when_roots_are_empty(tmp_path):
    project = make_project(tmp_path / "app")

    assert resolve_projects([], project / "subdir") == [
        Project(project.name, project.resolve())
    ]
    assert resolve_projects([], tmp_path / "outside") == []


def test_split_project_paths_trims_ignores_empty_and_expands_tilde(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert split_project_paths(" ~/one, ,~/two ,, ") == [tmp_path / "one", tmp_path / "two"]


def test_resolve_explicit_projects_uses_relative_paths_and_preserves_order(tmp_path):
    first = make_project(tmp_path / "zeta")
    second = make_project(tmp_path / "alpha")

    assert resolve_explicit_projects(["zeta", "alpha"], cwd=tmp_path) == [
        Project("zeta", first.resolve()), Project("alpha", second.resolve())
    ]


def test_resolve_explicit_projects_deduplicates_resolved_paths(tmp_path):
    project = make_project(tmp_path / "app")

    assert resolve_explicit_projects(["app", str(project)], cwd=tmp_path) == [
        Project("app", project.resolve())
    ]


def test_resolve_explicit_projects_rejects_directory_without_snodo(tmp_path):
    (tmp_path / "ordinary").mkdir()

    with pytest.raises(ProjectResolutionError, match="ordinary.*not a Snodo project.*.snodo"):
        resolve_explicit_projects(["ordinary"], cwd=tmp_path)


def test_resolve_explicit_projects_rejects_missing_directory(tmp_path):
    with pytest.raises(ProjectResolutionError, match="missing.*not a directory"):
        resolve_explicit_projects(["missing"], cwd=tmp_path)


def test_resolve_explicit_projects_rejects_empty_entries(tmp_path):
    with pytest.raises(ProjectResolutionError, match="not a directory"):
        resolve_explicit_projects(["  "], cwd=tmp_path)


def test_resolve_explicit_projects_rejects_empty_list():
    assert split_project_paths(" , , ") == []
    with pytest.raises(ProjectResolutionError, match="No project directories"):
        resolve_explicit_projects([])


def test_split_project_paths_names_entry_with_unknown_tilde_user():
    with pytest.raises(ProjectResolutionError, match="~snodo-no-such-user/app.*home directory"):
        split_project_paths("~snodo-no-such-user/app")


def test_resolve_explicit_projects_names_entry_with_unknown_tilde_user(tmp_path):
    with pytest.raises(ProjectResolutionError, match="~snodo-no-such-user/app.*home directory"):
        resolve_explicit_projects(["~snodo-no-such-user/app"], cwd=tmp_path)
