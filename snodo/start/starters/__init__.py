"""Starter projects that ship inside Snodo.

The catalogue is data, in ``catalog.yml`` beside this module. Creating a
starter copies the folder beside it, writes a ``.gitignore`` and makes the
first commit in a new git repository on ``main``. Nothing is downloaded.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from snodo.start.project_checks import check_folder

STARTERS_DIR = Path(__file__).parent
CATALOG_PATH = STARTERS_DIR / "catalog.yml"
PROTOCOL_PATH = STARTERS_DIR / "protocol.yml"
STARTER_PROTOCOL_PATH = PROTOCOL_PATH

#: Seconds one git command may run while creating a starter.
GIT_TIMEOUT_SECONDS = 30

STARTER_GITIGNORE = "__pycache__/\n*.py[cod]\n.venv/\n.env\n"


class StarterError(ValueError):
    """A starter could not be listed, found or created."""


class StarterTask(str):
    """The words of a task, with the written decision it may go against."""

    def __new__(cls, text: str, against_decision: str | None = None) -> "StarterTask":
        task = super().__new__(cls, text)
        task._against_decision = against_decision or None
        return task

    @property
    def text(self) -> str:
        """Return the task's words."""
        return str(self)

    @property
    def against_decision(self) -> str | None:
        """Return the decision record this task goes against, if any."""
        return self._against_decision

    @property
    def decision(self) -> str | None:
        """Alias for :attr:`against_decision`."""
        return self._against_decision

    @property
    def goes_against_decision(self) -> str | None:
        """Alias for :attr:`against_decision`."""
        return self._against_decision


@dataclass(frozen=True)
class Starter:
    """One starter project a person can create and start working on."""

    id: str
    summary: str
    test_command: str
    first_task: StarterTask
    second_task: StarterTask

    @property
    def description(self) -> str:
        """Alias for :attr:`summary`."""
        return self.summary

    @property
    def tasks(self) -> tuple[StarterTask, StarterTask]:
        """Return the first and second task in order."""
        return (self.first_task, self.second_task)

    @property
    def second_task_decision(self) -> str | None:
        """Return the decision the second task goes against."""
        return self.second_task.against_decision

    @property
    def second_task_against_decision(self) -> str | None:
        """Alias for :attr:`second_task_decision`."""
        return self.second_task.against_decision

    @property
    def against_decision(self) -> str | None:
        """Return the decision the second task goes against."""
        return self.second_task.against_decision


def _text(value: Any) -> str:
    return " ".join(str(value).split())


def _task(value: Any, against_decision: str | None = None) -> StarterTask:
    if isinstance(value, dict):
        text = _text(value.get("text") or value.get("task") or "")
        decision = (
            value.get("against_decision")
            or value.get("decision")
            or value.get("goes_against_decision")
            or against_decision
        )
    else:
        text = _text(value or "")
        decision = against_decision
    if not text:
        raise StarterError("A starter task has no words.")
    return StarterTask(text, str(decision) if decision else None)


def _load_catalog() -> list[Starter]:
    try:
        raw = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise StarterError(f"Could not read the starter catalogue: {exc}") from exc
    entries = raw.get("starters", []) if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise StarterError("The starter catalogue must list starters.")

    starters: list[Starter] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("id"):
            raise StarterError("Every starter needs an id.")
        starter_id = str(entry["id"])
        summary = _text(entry.get("summary") or entry.get("description") or "")
        test_command = _text(entry.get("test_command") or "")
        if not summary or not test_command:
            raise StarterError(f"Starter {starter_id!r} needs a summary and test command.")
        second_decision = (
            entry.get("second_task_against_decision")
            or entry.get("second_task_decision")
            or entry.get("against_decision")
        )
        starters.append(
            Starter(
                id=starter_id,
                summary=summary,
                test_command=test_command,
                first_task=_task(entry.get("first_task")),
                second_task=_task(entry.get("second_task"), second_decision),
            )
        )
    return starters


def list_starters() -> list[Starter]:
    """Return the shipped starters in catalogue order."""
    return _load_catalog()


def get_starter(starter_id: str) -> Starter:
    """Return one starter by id, or raise :class:`StarterError`."""
    starters = list_starters()
    for starter in starters:
        if starter.id == starter_id:
            return starter
    available = ", ".join(starter.id for starter in starters)
    raise StarterError(f"Unknown starter {starter_id!r}. Available: {available}.")


def starter_protocol_path() -> Path:
    """Return the path of the protocol a starter project gets later."""
    return PROTOCOL_PATH


def read_starter_protocol() -> str:
    """Return the starter protocol YAML text."""
    return PROTOCOL_PATH.read_text(encoding="utf-8")


starter_protocol_text = read_starter_protocol


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run_git(folder: Path, *args: str) -> None:
    command = ["git", "-C", str(folder), *args]
    try:
        result = subprocess.run(  # noqa: S603, S607 - fixed argv, no shell; git comes from PATH
            command,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise StarterError(f"Could not run git {args[0]}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        raise StarterError(f"git {args[0]} failed: {detail}")


def _git_readiness_error(probe: Path) -> str | None:
    """Return a clear reason git cannot make the first commit, if any."""
    for check in check_folder(probe):
        if check.ok:
            continue
        if check.sentence == "This folder is not a git repository.":
            continue
        message = check.sentence
        if check.commands:
            message += " Run: " + "; ".join(check.commands)
        return message
    return None


def _remove_entry(entry: Path) -> None:
    if entry.is_symlink() or entry.is_file():
        with contextlib.suppress(OSError):
            entry.unlink()
    elif entry.is_dir():
        shutil.rmtree(entry, ignore_errors=True)


def _cleanup(
    folder: Path,
    *,
    existed: bool,
    created_ancestors: list[Path],
) -> None:
    if existed:
        children: list[Path] = []
        with contextlib.suppress(OSError):
            children = list(folder.iterdir())
        for child in children:
            _remove_entry(child)
    else:
        _remove_entry(folder)
    for ancestor in created_ancestors:
        with contextlib.suppress(OSError):
            ancestor.rmdir()


def create_starter(starter_id: str | Path, folder: str | Path) -> Path:
    """Create *starter_id* in *folder* and return the folder's path.

    The folder must not exist yet or must be empty. Its files are copied from
    the shipped starter, a ``.gitignore`` is written, and a git repository on
    branch ``main`` is made with one commit that uses the person's own git
    identity. On a failed step everything this function created is removed.
    """
    known = {starter.id for starter in list_starters()}
    if isinstance(starter_id, Path) or str(starter_id) not in known:
        if isinstance(folder, str) and folder in known:
            starter_id, folder = folder, starter_id
    starter = get_starter(str(starter_id))

    path = Path(folder).expanduser()
    existed = path.exists()
    if existed:
        if not path.is_dir():
            raise StarterError(f"{path} is not a folder.")
        if any(path.iterdir()):
            raise StarterError(
                f"The folder {path} already has files. Choose a new or empty folder."
            )

    probe = path / ".starter-readiness-check" if existed else path
    readiness = _git_readiness_error(probe)
    if readiness is not None:
        raise StarterError(readiness)

    source = STARTERS_DIR / starter.id
    if not source.is_dir():
        raise StarterError(f"The files for starter {starter.id!r} are missing.")

    created_ancestors: list[Path] = []
    cursor = path
    while not cursor.exists() and cursor.parent != cursor:
        created_ancestors.append(cursor)
        cursor = cursor.parent

    try:
        if not existed:
            path.mkdir(parents=True)
        shutil.copytree(source, path, dirs_exist_ok=True)
        (path / ".gitignore").write_text(STARTER_GITIGNORE, encoding="utf-8")
        _run_git(path, "init", "-b", "main")
        _run_git(path, "add", "-A")
        _run_git(path, "commit", "-m", "Initial commit")
    except Exception as exc:
        _cleanup(
            path,
            existed=existed,
            created_ancestors=created_ancestors[1:],
        )
        if isinstance(exc, StarterError):
            raise
        raise StarterError(f"Could not create starter {starter.id!r}: {exc}") from exc
    return path


create_starter_project = create_starter

__all__ = [
    "CATALOG_PATH",
    "PROTOCOL_PATH",
    "STARTER_PROTOCOL_PATH",
    "STARTERS_DIR",
    "Starter",
    "StarterError",
    "StarterTask",
    "create_starter",
    "create_starter_project",
    "get_starter",
    "list_starters",
    "read_starter_protocol",
    "starter_protocol_path",
    "starter_protocol_text",
]
