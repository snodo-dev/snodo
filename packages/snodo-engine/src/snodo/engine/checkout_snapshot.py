"""Content snapshots of the primary Git checkout, excluding engine runtime state."""

from __future__ import annotations

import hashlib
import posixpath
import time
from collections.abc import Collection

import yaml
from dataclasses import dataclass
from pathlib import Path

from git import GitCommandError, GitCommandNotFound, InvalidGitRepositoryError

from snodo.tools.git import open_repo


@dataclass(frozen=True)
class CheckoutSnapshot:
    root: Path
    head: str
    fingerprints: dict[str, str]
    truncated: bool = False
    taken_at: float = 0.0
    running_plan: str | None = None


@dataclass(frozen=True)
class SnapshotResult:
    """A snapshot operation result; unavailable is distinct from unchanged."""

    snapshot: CheckoutSnapshot | None = None
    changed_paths: tuple[str, ...] = ()
    available: bool = True
    reason: str | None = None
    truncated: bool = False


def _excluded(name: str, running_plan: str | None = None) -> bool:
    """Ignore generated state under .snodo; retain only authored definitions."""
    if not name.startswith(".snodo/"):
        return False
    parts = name.split("/")
    if len(parts) == 2 and parts[1] == "protocol.yml":
        return False
    if len(parts) >= 4 and parts[1] == "plans":
        if running_plan is not None and parts[2] != running_plan:
            return True
        if len(parts) == 4 and parts[3] == "plan.yml":
            return False
        if len(parts) >= 5 and parts[3].startswith("wave_"):
            return False
    return True


def _resolve_plan_directory(root: Path, plan_name: str | None) -> str | None:
    """Resolve the unique directory declaring plan_name; invalid/ambiguous is unknown."""
    if not isinstance(plan_name, str) or not plan_name.strip():
        return None
    matches: list[str] = []
    try:
        for directory in (root / ".snodo" / "plans").iterdir():
            if not directory.is_dir() or not (directory / "plan.yml").is_file():
                continue
            try:
                data = yaml.safe_load((directory / "plan.yml").read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                continue
            if isinstance(data, dict) and data.get("name") == plan_name:
                matches.append(directory.name)
    except OSError:
        return None
    if len(matches) != 1:
        return None
    candidate = matches[0]
    if candidate in {".", ".."} or "/" in candidate or "\\" in candidate:
        return None
    return candidate


def _primary_root(path: Path) -> Path:
    repo = open_repo(str(path))
    listing = repo.git.worktree("list", "--porcelain")
    for block in listing.split("\n\n"):
        line = next((x for x in block.splitlines() if x.startswith("worktree ")), None)
        if line:
            return Path(line[9:]).resolve()
    raise RuntimeError("Git did not report a primary checkout")


def _owned(name: str, owned_paths: tuple[str, ...]) -> bool:
    """Match repo-relative paths on component boundaries; empty means all paths."""
    name = name.replace("\\", "/")
    return not owned_paths or any(path == "." or name == path or name.startswith(path + "/") for path in owned_paths)


def _state(root: Path, max_paths: int, running_plan: str | None = None, owned_paths: tuple[str, ...] = ()) -> tuple[str, dict[str, str], bool]:
    repo = open_repo(str(root), search_parent_directories=False)
    head = repo.head.commit.hexsha
    raw = repo.git.status("--porcelain=v1", "-z", "--untracked-files=all")
    fields = raw.split("\0")
    paths: set[str] = set()
    i = 0
    while i < len(fields):
        record = fields[i]
        i += 1
        if not record:
            continue
        paths.add(record[3:])
        if record[:2].strip() in {"R", "C"} and i < len(fields):
            paths.add(fields[i])
            i += 1
    names = sorted(name for name in paths if not _excluded(name, running_plan) and _owned(name, owned_paths))
    truncated = len(names) > max_paths
    fingerprints: dict[str, str] = {}
    for name in names[:max_paths]:
        file = root / name
        if not file.exists() and not file.is_symlink():
            value = "<deleted>"
        elif file.is_symlink():
            value = "symlink:" + str(file.readlink())
        elif file.is_file():
            value = hashlib.sha256(file.read_bytes()).hexdigest()
        else:
            value = "<non-file>"
        fingerprints[name] = value
    return head, fingerprints, truncated


def take_checkout_snapshot(path: str | Path, *, max_paths: int = 1000, plan_name: str | None = None) -> SnapshotResult:
    """Capture HEAD and content fingerprints for changed paths in the primary checkout."""
    try:
        if max_paths < 0:
            raise ValueError("max_paths must be non-negative")
        root = _primary_root(Path(path).resolve())
        running_plan = _resolve_plan_directory(root, plan_name)
        head, fingerprints, truncated = _state(root, max_paths, running_plan)
        return SnapshotResult(snapshot=CheckoutSnapshot(root, head, fingerprints, truncated, time.time(), running_plan), truncated=truncated)
    except (OSError, GitCommandError, GitCommandNotFound, InvalidGitRepositoryError, RuntimeError, ValueError) as exc:
        return SnapshotResult(available=False, reason=str(exc))


def _head_move_is_operator_owned(repo, old_head: str, new_head: str, running_plan: str | None, owned_paths: tuple[str, ...] = ()) -> bool:
    """Whether all committed paths in an unjournaled HEAD move are operator owned."""
    try:
        output = repo.git.diff("--name-only", "-z", old_head, new_head, "--")
    except (GitCommandError, GitCommandNotFound):
        return False
    paths = output.split("\0")
    if paths and paths[-1] == "":
        paths.pop()
    return bool(paths) and all(_excluded(path, running_plan) or not _owned(path, owned_paths) for path in paths)


def compare_checkout_snapshot(snapshot: CheckoutSnapshot, *, max_paths: int = 1000, owned_paths: Collection[str | Path] | None = None) -> SnapshotResult:
    """Return changed paths, optionally restricted to repo-relative owned files or directories.

    None or an empty collection watches all paths. Existing exclusions still apply.
    """
    try:
        if max_paths < 0:
            raise ValueError("max_paths must be non-negative")
        owned = tuple(posixpath.normpath(str(path).replace("\\", "/")) for path in (owned_paths or ()))
        head, current, current_truncated = _state(snapshot.root, max_paths=max(max_paths, len(snapshot.fingerprints)) + 1, running_plan=snapshot.running_plan, owned_paths=owned)
        names = set(snapshot.fingerprints) | set(current)
        changed = sorted(name for name in names if _owned(name, owned) and snapshot.fingerprints.get(name) != current.get(name))
        if head != snapshot.head:
            repo = open_repo(str(snapshot.root), search_parent_directories=False)
            journaled_move = False
            if not repo.head.is_detached:
                from snodo.infrastructure.branch_move_journal import is_snodo_move

                journaled_move = is_snodo_move(
                    snapshot.root,
                    repo.active_branch.name,
                    head,
                    snapshot.taken_at,
                )
            if not journaled_move and not _head_move_is_operator_owned(
                repo, snapshot.head, head, snapshot.running_plan, owned
            ):
                changed.append("<HEAD>")
            changed.sort()
        capped = snapshot.truncated or current_truncated or len(changed) > max_paths
        return SnapshotResult(changed_paths=tuple(changed[:max_paths]), truncated=capped)
    except (OSError, GitCommandError, GitCommandNotFound, InvalidGitRepositoryError, RuntimeError, ValueError) as exc:
        return SnapshotResult(available=False, reason=str(exc))
