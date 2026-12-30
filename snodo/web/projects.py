"""Read-only discovery of Snodo projects for the local web dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from snodo.infrastructure.paths import resolve_project_root


@dataclass(frozen=True)
class Project:
    """A discovered project, identified by its folder name and absolute path."""

    name: str
    path: Path


def discover_projects(roots: Iterable[str | Path], max_depth: int = 3) -> list[Project]:
    """Find projects below *roots*, without descending into a found project."""
    excluded = {"node_modules", ".venv", "build", "dist"}
    found: dict[Path, Project] = {}

    def visit(directory: Path, depth: int) -> None:
        try:
            if (directory / ".snodo").is_dir():
                resolved = directory.resolve()
                found.setdefault(resolved, Project(directory.name, resolved))
                return
            if depth >= max_depth:
                return
            children = sorted(
                (entry for entry in directory.iterdir() if entry.is_dir()),
                key=lambda entry: entry.name,
            )
        except OSError:
            return

        for child in children:
            if child.name.startswith(".") or child.name in excluded:
                continue
            visit(child, depth + 1)

    for root in roots:
        visit(Path(root).expanduser(), 0)

    return sorted(found.values(), key=lambda project: project.name)


def resolve_projects(
    roots: Iterable[str | Path], cwd: str | Path
) -> list[Project]:
    """Return cwd's project first, followed by discovered projects in order.

    If cwd is outside a project, return only the discovered projects. Projects
    found both ways appear once, compared by resolved path.
    """
    projects = discover_projects(roots)
    project_root = resolve_project_root(str(cwd))
    if project_root is None:
        return projects
    path = Path(project_root).resolve()
    return [Project(path.name, path), *(
        project for project in projects if project.path.resolve() != path
    )]


class ProjectResolutionError(ValueError):
    """Raised when explicitly named dashboard projects cannot be resolved."""


def _expand_entry(entry: str | Path) -> Path:
    """Expand a leading tilde, naming the entry when the home directory is unknown."""
    try:
        return Path(entry).expanduser()
    except RuntimeError as exc:
        raise ProjectResolutionError(
            f"Project entry '{entry}' starts with ~ but no matching home directory "
            "was found (did you mean ~/...?)"
        ) from exc


def split_project_paths(text: str) -> list[Path]:
    """Split comma-separated project paths, expanding leading tildes."""
    return [_expand_entry(entry.strip()) for entry in text.split(",") if entry.strip()]


def resolve_explicit_projects(
    entries: Iterable[str | Path], cwd: str | Path | None = None
) -> list[Project]:
    """Resolve explicitly named project directories in input order."""
    base = Path.cwd() if cwd is None else Path(cwd).expanduser()
    projects: list[Project] = []
    seen: set[Path] = set()
    for raw_entry in entries:
        entry = str(raw_entry)
        path = _expand_entry(entry)
        if not path.is_absolute():
            path = base / path
        if not path.is_dir():
            raise ProjectResolutionError(f"Project entry '{entry}' is not a directory")
        if not (path / ".snodo").is_dir():
            raise ProjectResolutionError(
                f"Project entry '{entry}' is not a Snodo project: no .snodo directory"
            )
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            projects.append(Project(resolved.name, resolved))
    if not projects:
        raise ProjectResolutionError("No project directories were specified")
    return projects


def add_project(app: Any, path: str | Path) -> Project:
    """Add *path* to a running dashboard app unless it is already present."""
    resolved = Path(path).expanduser().resolve()
    for existing in app.state.projects:
        try:
            if Path(existing.path).expanduser().resolve() == resolved:
                return existing
        except OSError:
            continue
    project = Project(resolved.name, resolved)
    app.state.projects.append(project)
    return project
