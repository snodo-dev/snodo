"""Read a change in one place, from a pull request or from two git refs.

A change is the pair of commits, their three-dot diff, the names of the changed
files, and (for a pull request) the request's number, title and description.
Reading a pull request asks the code-host provider for its refs and, when the
provider can answer, for its title and description.  The title and description
are optional: a provider may leave them out, or the discussion may be
unreadable, and the change is still read from git.

Nothing here needs a ``.snodo`` folder; the repository is found from git.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ChangeError(ValueError):
    """A change could not be read."""


#: Older name used when callers want to distinguish the failure explicitly.
ChangeReadError = ChangeError


class _ChangedFiles(tuple):
    """A tuple of paths that also compares equal to the same list of paths."""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, list):
            return list(self) == other
        return tuple.__eq__(self, other)

    __hash__ = tuple.__hash__


@dataclass(frozen=True)
class Change:
    """Everything known about one change."""

    base_commit: str
    head_commit: str
    diff: str
    changed_files: tuple[str, ...]
    number: int | str | None = None
    title: str | None = None
    description: str | None = None
    base_ref: str | None = field(default=None, compare=False, repr=False)
    head_ref: str | None = field(default=None, compare=False, repr=False)

    @property
    def base(self) -> str:
        return self.base_commit

    @property
    def head(self) -> str:
        return self.head_commit

    @property
    def files(self) -> tuple[str, ...]:
        return self.changed_files

    @property
    def changed_file_names(self) -> tuple[str, ...]:
        return self.changed_files

    @property
    def change_request(self) -> int | str | None:
        return self.number

    @property
    def pull_request(self) -> int | str | None:
        return self.number

    @property
    def change_number(self) -> int | str | None:
        return self.number

    @property
    def pr_number(self) -> int | str | None:
        return self.number

    @property
    def body(self) -> str | None:
        return self.description

    @property
    def base_sha(self) -> str:
        return self.base_commit

    @property
    def head_sha(self) -> str:
        return self.head_commit

    @property
    def pr(self) -> int | str | None:
        return self.number

    @property
    def filenames(self) -> tuple[str, ...]:
        return self.changed_files

    @property
    def file_names(self) -> tuple[str, ...]:
        return self.changed_files

    @property
    def changed_paths(self) -> tuple[str, ...]:
        return self.changed_files

    @property
    def paths(self) -> tuple[str, ...]:
        return self.changed_files

    @property
    def commits(self) -> tuple[str, str]:
        return self.base_commit, self.head_commit


def _history_message(ref: Any) -> str:
    return (
        f"Commit {str(ref)!r} is not in the local repository. "
        "The checkout needs the full history; set fetch-depth: 0."
    )


def _open_repository(repository_root: str | Path | None):
    from git import Repo
    from git.exc import InvalidGitRepositoryError, NoSuchPathError

    path = Path(repository_root) if repository_root is not None else Path.cwd()
    try:
        return Repo(str(path), search_parent_directories=True)
    except (InvalidGitRepositoryError, NoSuchPathError) as exc:
        raise ChangeError(f"Not inside a git repository: {path}") from exc


def _repository_root(repository, fallback: str | Path | None) -> str:
    working_tree = getattr(repository, "working_tree_dir", None)
    if working_tree:
        return str(working_tree)
    if fallback is not None:
        return str(fallback)
    return str(Path.cwd())


def _resolve_commit(repository, ref: Any) -> str:
    try:
        return repository.commit(ref).hexsha
    except Exception as exc:  # noqa: BLE001 - GitPython raises several lookup errors
        raise ChangeError(_history_message(ref)) from exc


def _read_range(
    repository_root: str | Path | None,
    base: Any,
    head: Any,
    *,
    number: int | str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> Change:
    if not base or not head:
        raise ChangeError("A base/head ref range or --pr is required")
    from git.exc import GitCommandError

    repository = _open_repository(repository_root)
    try:
        base_commit = _resolve_commit(repository, base)
        head_commit = _resolve_commit(repository, head)
        try:
            diff = repository.git.diff(
                "--no-ext-diff", "--no-renames", f"{base_commit}...{head_commit}", "--",
            )
            names_raw = repository.git.diff(
                "--no-ext-diff", "--no-renames", "--name-only", "-z",
                f"{base_commit}...{head_commit}", "--",
            )
        except GitCommandError as exc:
            detail = str(exc).lower()
            if any(token in detail for token in (
                "bad revision", "unknown revision", "no merge base", "shallow",
            )):
                raise ChangeError(
                    "The checkout needs the full history; set fetch-depth: 0."
                ) from exc
            raise
        if not diff.strip():
            raise ChangeError(f"No changes found between {base} and {head}")
        names = _ChangedFiles(
            name for name in str(names_raw).split("\0") if name
        )
        return Change(
            base_commit=base_commit,
            head_commit=head_commit,
            diff=diff,
            changed_files=names,
            number=number,
            title=title,
            description=description,
            base_ref=str(base),
            head_ref=str(head),
        )
    finally:
        repository.close()


def _detect_provider(repository_root: str | Path | None, metadata: dict | None):
    from snodo.providers.registry import detect_provider

    repository = _open_repository(repository_root)
    try:
        root = _repository_root(repository, repository_root)
    finally:
        repository.close()
    return detect_provider(root, metadata)


def _read_discussion(provider, number: int | str) -> tuple[str | None, str | None]:
    if provider is None:
        return None, None
    reader = getattr(provider, "read_change_request_discussion", None)
    if not callable(reader):
        reader = getattr(provider, "read_pr_comments", None)
    if not callable(reader):
        return None, None
    try:
        raw = reader(str(number))
        data = raw if isinstance(raw, dict) else json.loads(raw)
    except Exception:  # noqa: BLE001 - title/description are optional
        return None, None
    if not isinstance(data, dict):
        return None, None
    title = data.get("title")
    description = data.get("description")
    if title is not None and not isinstance(title, str):
        title = str(title)
    if description is not None and not isinstance(description, str):
        description = str(description)
    return title, description


def _read_pull_request_change(
    repository_root: str | Path | None,
    number: int | str,
    *,
    provider=None,
    protocol_metadata: dict | None = None,
) -> Change:
    active_provider = provider
    if active_provider is None:
        active_provider = _detect_provider(repository_root, protocol_metadata)
    base, head = active_provider.resolve_change_request_refs(str(number))
    title, description = _read_discussion(active_provider, number)
    return _read_range(
        repository_root, base, head,
        number=number, title=title, description=description,
    )


def _is_directory(value: Any) -> bool:
    try:
        return isinstance(value, (str, Path)) and Path(value).is_dir()
    except OSError:
        return False


def _normalize_aliases(kwargs: dict[str, Any]) -> dict[str, Any]:
    values = dict(kwargs)
    if values.get("repository_root") is None:
        for alias in ("root", "repo_root", "project_root"):
            if values.get(alias) is not None:
                values["repository_root"] = values[alias]
                break
    if values.get("change_request") is None:
        for alias in ("pr", "number", "change_number", "pull_request", "pr_number"):
            if values.get(alias) is not None:
                values["change_request"] = values[alias]
                break
    return values


def read_change(
    repository_root: str | Path | None = None,
    base: str | None = None,
    head: str | None = None,
    change_request: int | str | None = None,
    *,
    provider=None,
    protocol_metadata: dict | None = None,
    **aliases: Any,
) -> Change:
    """Read a change from ``base``/``head`` refs or a change-request number."""
    values = _normalize_aliases({
        "repository_root": repository_root,
        "change_request": change_request,
        **aliases,
    })
    repository_root = values["repository_root"]
    change_request = values["change_request"]
    provider = values.get("provider", provider)
    protocol_metadata = values.get("protocol_metadata", protocol_metadata)
    if base is not None and head is None and change_request is None:
        if not isinstance(base, str) or provider is not None:
            change_request, base = base, None
    if change_request is not None:
        if (base is not None) or (head is not None):
            raise ChangeError("Provide both --base and --head, or use --pr.")
        return _read_pull_request_change(
            repository_root, change_request,
            provider=provider, protocol_metadata=protocol_metadata,
        )
    if (base is None) != (head is None):
        raise ChangeError("Provide both --base and --head, or use --pr.")
    if not base:
        raise ChangeError("A base/head ref range or --pr is required")
    return _read_range(repository_root, base, head)


def read_change_from_refs(*args: Any, **kwargs: Any) -> Change:
    """Read a change between two git refs.

    Accepts ``(repository_root, base, head)`` or ``(base, head, repository_root)``
    positionally, as well as keyword arguments.
    """
    values = _normalize_aliases(kwargs)
    repository_root = values.get("repository_root")
    base = values.get("base")
    head = values.get("head")
    remaining = list(args)
    if len(remaining) == 3:
        first, second, third = remaining
        if repository_root is None:
            if _is_directory(first) or not _is_directory(third):
                repository_root, base, head = first, second, third
            else:
                base, head, repository_root = first, second, third
        else:
            base, head = first, second
    elif len(remaining) == 2:
        first, second = remaining
        if base is None and head is None:
            base, head = first, second
        elif base is None:
            if _is_directory(first) and repository_root is None:
                repository_root, base = first, second
            else:
                base = first
        elif head is None:
            if _is_directory(second) and repository_root is None:
                head, repository_root = first, second
            else:
                head = second
        elif repository_root is None:
            repository_root = first
        else:
            raise TypeError("read_change_from_refs received too many positional arguments")
    elif len(remaining) == 1:
        value = remaining[0]
        if base is None:
            base = value
        elif head is None:
            if _is_directory(value) and repository_root is None:
                repository_root = value
            else:
                head = value
        elif repository_root is None:
            repository_root = value
        else:
            raise TypeError("read_change_from_refs received too many positional arguments")
    return _read_range(repository_root, base, head)


def read_change_from_pull_request(*args: Any, **kwargs: Any) -> Change:
    """Read a change for a pull/merge request number through a provider."""
    values = _normalize_aliases(kwargs)
    repository_root = values.get("repository_root")
    number = values.get("change_request")
    provider = values.get("provider")
    protocol_metadata = values.get("protocol_metadata")
    remaining = list(args)
    if len(remaining) == 1:
        value = remaining[0]
        if _is_directory(value) and repository_root is None and number is not None:
            repository_root = value
        elif number is None:
            number = value
        elif repository_root is None:
            repository_root = value
        else:
            raise TypeError("read_change_from_pull_request received too many positional arguments")
    elif len(remaining) == 2:
        first, second = remaining
        if _is_directory(first) and not _is_directory(second):
            repository_root, number = first, second
        elif _is_directory(second) and not _is_directory(first):
            number, repository_root = first, second
        elif number is None:
            number, provider = first, second
        else:
            repository_root, number = first, second
    elif len(remaining) == 3:
        first, second, third = remaining
        if _is_directory(first):
            repository_root, number, provider = first, second, third
        elif _is_directory(third):
            number, provider, repository_root = first, second, third
        else:
            repository_root, number, provider = first, second, third
    elif remaining:
        raise TypeError("read_change_from_pull_request received too many positional arguments")
    if number is None:
        raise ChangeError("A pull/merge request number is required")
    return _read_pull_request_change(
        repository_root, number,
        provider=provider, protocol_metadata=protocol_metadata,
    )


# Descriptive aliases for callers that name the two readings directly.
read_refs = read_change_from_refs
read_ref_range = read_change_from_refs
read_change_refs = read_change_from_refs
read_pull_request = read_change_from_pull_request
read_pull_request_change = read_change_from_pull_request
read_change_request = read_change_from_pull_request
read_pr = read_change_from_pull_request


__all__ = [
    "Change",
    "ChangeError",
    "ChangeReadError",
    "read_change",
    "read_change_from_refs",
    "read_change_from_pull_request",
    "read_change_refs",
    "read_change_request",
    "read_pr",
    "read_pull_request",
    "read_pull_request_change",
    "read_ref_range",
    "read_refs",
]
