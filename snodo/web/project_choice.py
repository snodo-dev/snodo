"""Resolve the project a web dashboard request asks for."""

from __future__ import annotations

import os
from starlette.requests import Request

from snodo.web.projects import Project


def _normalized_path(value: str | os.PathLike[str]) -> str:
    return os.path.normpath(os.fspath(value))


def find_project(request: Request, name: str | os.PathLike[str]) -> Project | None:
    """Return the project with this folder name or absolute path, or None.

    Folder names match the first project with that name. Absolute paths are
    compared against the known projects without touching the filesystem, so
    either of two projects with the same folder name can be found by path.
    """
    if isinstance(name, os.PathLike):
        name = os.fspath(name)
    if not isinstance(name, str) or not name:
        return None

    projects = request.app.state.projects
    for project in projects:
        if project.name == name:
            return project

    if not os.path.isabs(name):
        return None
    wanted = _normalized_path(name)
    for project in projects:
        if _normalized_path(project.path) == wanted:
            return project
    return None


def chosen_projects(request: Request) -> list[Project] | None:
    """Return the requested project, all projects when absent, or None if unknown."""
    value = request.query_params.get("project")
    if value is None:
        return list(request.app.state.projects)
    project = find_project(request, value)
    if project is None:
        return None
    return [project]
