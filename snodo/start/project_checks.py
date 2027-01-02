"""Read-only checks for whether a folder is ready for a Snodo run.

A task runs on a copy of the last commit, so a project needs git, an identity
to commit with, a repository, a first commit and a branch. This module answers
those questions before a run starts. It only reads: it never changes git
settings, never makes a commit, and never makes a network call.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from snodo.project import _is_system_root_or_temp

#: Seconds a read-only git command may run before it is stopped.
GIT_TIMEOUT_SECONDS = 5

_MAKE_PROJECT_COMMANDS = ("mkdir ~/my-project", "cd ~/my-project")


@dataclass(frozen=True)
class ProjectCheck:
    """One readiness check with its plain sentence and fixing commands."""

    sentence: str
    ok: bool
    commands: tuple[str, ...] = ()


def _git_env() -> dict[str, str]:
    """Return an environment that keeps read-only git commands non-interactive."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_git(folder: Path | None, *args: str) -> subprocess.CompletedProcess[str] | None:
    """Run one read-only git query, or return None on a missing git or timeout.

    *folder* is passed as ``-C`` only when it exists; calling ``git config``
    for a folder that does not exist yet would fail before reading the global
    settings.
    """
    command = ["git"]
    if folder is not None:
        command.extend(["-C", str(folder)])
    command.extend(args)
    try:
        return subprocess.run(  # noqa: S603, S607 - fixed argv, no shell; git comes from PATH
            command,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _git_install_commands() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("brew install git",)
    if sys.platform.startswith("linux"):
        return ("sudo apt-get install git",)
    if sys.platform.startswith("win"):
        return ("winget install --id Git.Git",)
    return ("install git",)


def _git_check() -> ProjectCheck:
    if shutil.which("git") is not None:
        return ProjectCheck("Git is installed.", True)
    return ProjectCheck(
        "Git is not installed.",
        False,
        _git_install_commands(),
    )


def _identity_config(folder: Path | None, key: str) -> str:
    """Read *key* from the repository's own settings, then the global ones."""
    if folder is not None:
        local = _run_git(folder, "config", "--local", "--get", key)
        if local is not None and local.returncode == 0 and local.stdout.strip():
            return local.stdout.strip()
    global_value = _run_git(None, "config", "--global", "--get", key)
    if global_value is not None and global_value.returncode == 0:
        return global_value.stdout.strip()
    return ""


def _has_identity(folder: Path | None) -> tuple[bool, bool]:
    """Return whether git knows a name and an email, without keeping either."""
    name = next(
        (
            os.environ.get(variable, "").strip()
            for variable in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")
            if os.environ.get(variable, "").strip()
        ),
        "",
    )
    email = next(
        (
            os.environ.get(variable, "").strip()
            for variable in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL", "EMAIL")
            if os.environ.get(variable, "").strip()
        ),
        "",
    )
    has_name = bool(name or _identity_config(folder, "user.name"))
    has_email = bool(email or _identity_config(folder, "user.email"))
    return has_name, has_email


def _identity_check(folder: Path | None) -> ProjectCheck:
    has_name, has_email = _has_identity(folder)
    if has_name and has_email:
        return ProjectCheck("Git knows your name and email.", True)

    if not has_name and not has_email:
        sentence = "Git does not know your name and email."
    elif not has_name:
        sentence = "Git does not know your name."
    else:
        sentence = "Git does not know your email."

    commands: list[str] = []
    if not has_name:
        commands.append('git config --global user.name "Your Name"')
    if not has_email:
        commands.append('git config --global user.email "you@example.com"')
    return ProjectCheck(sentence, False, tuple(commands))


def _refusal_check(folder: Path) -> ProjectCheck | None:
    try:
        resolved = folder.resolve()
    except OSError:
        resolved = folder
    try:
        home = Path.home().resolve()
    except (OSError, RuntimeError):
        home = None
    if home is not None and resolved == home:
        return ProjectCheck(
            "Cannot initialise a Snodo project at your home directory. "
            "Create a project directory first.",
            False,
            _MAKE_PROJECT_COMMANDS,
        )
    if _is_system_root_or_temp(folder):
        return ProjectCheck(
            "Cannot initialise a Snodo project at system root directory. "
            "Create a project directory first.",
            False,
            _MAKE_PROJECT_COMMANDS,
        )
    return None


def _repository_check(folder: Path) -> ProjectCheck:
    result = _run_git(folder, "rev-parse", "--is-inside-work-tree")
    if result is not None and result.returncode == 0 and result.stdout.strip() == "true":
        return ProjectCheck("This folder is a git repository.", True)
    return ProjectCheck(
        "This folder is not a git repository.",
        False,
        ("git init -b main",),
    )


def has_commits(folder: str | Path) -> bool:
    """Return whether the repository in *folder* has a commit at HEAD.

    Reads only: a missing repository or an unborn branch answers False.
    """
    result = _run_git(Path(folder), "rev-parse", "--quiet", "--verify", "HEAD")
    return result is not None and result.returncode == 0 and bool(result.stdout.strip())


def _commit_check(folder: Path) -> ProjectCheck:
    if has_commits(folder):
        return ProjectCheck("This repository has a first commit.", True)
    return ProjectCheck(
        "This repository has no commits yet.",
        False,
        ("git add -A", 'git commit -m "Initial commit"'),
    )


def _branch_check(folder: Path) -> ProjectCheck:
    result = _run_git(folder, "symbolic-ref", "--quiet", "--short", "HEAD")
    if result is not None and result.returncode == 0 and result.stdout.strip():
        return ProjectCheck("This repository is on a branch.", True)
    return ProjectCheck(
        "This repository is not on a branch (detached HEAD).",
        False,
        ("git switch -c work",),
    )


def uncommitted_paths(folder: str | Path) -> list[str] | None:
    """Return the paths with uncommitted changes, or None if git cannot answer.

    Reads only. A path that is renamed appears under its new name.
    """
    result = _run_git(Path(folder), "status", "--porcelain", "--untracked-files=all")
    if result is None or result.returncode != 0:
        return None
    paths: list[str] = []
    for line in result.stdout.splitlines():
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        paths.append(path)
    return paths


def check_folder(folder: str | Path) -> list[ProjectCheck]:
    """Return readiness checks for *folder* in their fixed order.

    The checks are: git is installed; git knows a name and an email; the
    folder is a git repository; it has a first commit; it is on a branch. A
    folder that does not exist yet gets only the first two checks because it
    is a project snodo will create. A home or system folder is refused with a
    single failed check, as ``snodo init`` refuses it.

    Reads only: no git settings are changed, no commit is made and no network
    call is made. The name and email themselves are never part of the result.
    """
    path = Path(folder).expanduser()

    refusal = _refusal_check(path)
    if refusal is not None:
        return [refusal]

    checks = [_git_check()]
    if not checks[0].ok:
        return checks

    exists = path.exists()
    checks.append(_identity_check(path if exists else None))
    if not exists:
        return checks

    checks.append(_repository_check(path))
    if not checks[-1].ok:
        return checks

    checks.append(_commit_check(path))
    checks.append(_branch_check(path))
    return checks
