"""Choose a getting-started project and put its house rules in place.

This module glues together the pieces the getting-started flow already has:
the shipped starters, the folder readiness checks, the local ``start.json``
memory and the existing ``snodo init`` command. Every function returns plain
data for a screen to show. None prints or asks a question, and the current
folder of the running process never changes.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from snodo.cli.commands import PROTOCOL_TEMPLATES
from snodo.cli.commands.init_cmd import CONSENT_WARNING, _detect_test_command
from snodo.start.memory import StartMemory, load_start, protocol_fingerprint, save_start
from snodo.start.project_checks import ProjectCheck, check_folder
from snodo.start.starters import create_starter, read_starter_protocol

__all__ = [
    "HouseRules",
    "HouseRulesResult",
    "ProjectChoice",
    "ProjectStepError",
    "choose_own_project",
    "choose_project",
    "choose_starter",
    "describe_house_rules",
    "set_up_house_rules",
]

#: Seconds one git command may run while setting up house rules.
GIT_TIMEOUT_SECONDS = 30
#: Seconds ``snodo init`` may run in its subprocess.
INIT_TIMEOUT_SECONDS = 120
#: Commit message for the files Snodo puts in the project.
HOUSE_RULES_COMMIT_MESSAGE = "chore: add Snodo house rules"

_NOOP_MARKERS = ("no test_command configured",)


class ProjectStepError(ValueError):
    """A project could not be chosen or its house rules could not be written."""


@dataclass(frozen=True)
class ProjectChoice:
    """A remembered project choice together with its folder checks."""

    kind: str
    path: str
    starter: str | None
    checks: tuple[ProjectCheck, ...] = ()

    @property
    def is_starter(self) -> bool:
        """Whether this project came from a starter."""
        return self.kind == "starter"

    @property
    def ready(self) -> bool:
        """Whether every folder check passed."""
        return bool(self.checks) and all(check.ok for check in self.checks)

    @property
    def missing(self) -> tuple[str, ...]:
        """Return the sentences of the checks that failed."""
        return tuple(check.sentence for check in self.checks if not check.ok)


@dataclass(frozen=True)
class HouseRules:
    """What the project's house rules judge, before they are written."""

    kind: str
    protocol_source: str
    before_code: tuple[str, ...]
    after_code: tuple[str, ...]
    test_command: str | None
    test_command_editable: bool
    agreement_policy: str
    delivery: str
    when_all_agree: str
    trust_warning: str = CONSENT_WARNING


@dataclass(frozen=True)
class HouseRulesResult:
    """The plain result of setting up house rules."""

    project: str
    protocol_path: str
    set_up: bool
    kept_existing: bool
    trusted: bool
    written_files: tuple[str, ...]
    committed: bool
    commit: str | None
    left_alone: tuple[str, ...]
    rules: HouseRules
    sentence: str

    @property
    def done(self) -> bool:
        """Whether the house rules are now in place."""
        return self.set_up or self.kept_existing


def _remember_choice(
    path: Path,
    starter: str | None,
    home: str | Path | None,
) -> StartMemory:
    memory = load_start(home)
    updated = replace(memory, project=str(path), starter=starter)
    save_start(updated, home)
    return updated


def choose_starter(
    starter_id: str,
    folder: str | Path,
    *,
    home: str | Path | None = None,
) -> ProjectChoice:
    """Create *starter_id* in *folder*, remember it and return its checks."""
    created = create_starter(str(starter_id), folder)
    path = created.expanduser().resolve()
    _remember_choice(path, str(starter_id), home)
    return ProjectChoice(
        kind="starter",
        path=str(path),
        starter=str(starter_id),
        checks=tuple(check_folder(path)),
    )


def choose_own_project(
    folder: str | Path,
    *,
    home: str | Path | None = None,
) -> ProjectChoice:
    """Remember the person's own folder and return its readiness checks."""
    path = Path(folder).expanduser()
    if not path.exists() or not path.is_dir():
        raise ProjectStepError(f"The folder {path} does not exist.")
    path = path.resolve()
    _remember_choice(path, None, home)
    return ProjectChoice(
        kind="own",
        path=str(path),
        starter=None,
        checks=tuple(check_folder(path)),
    )


def choose_project(
    *,
    starter_id: str | None = None,
    folder: str | Path,
    home: str | Path | None = None,
) -> ProjectChoice:
    """Choose a starter or the person's own folder and remember the choice."""
    if starter_id is not None:
        return choose_starter(starter_id, folder, home=home)
    return choose_own_project(folder, home=home)


def _clean_command(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    command = value.strip()
    if not command or any(marker in command for marker in _NOOP_MARKERS):
        return None
    return command


def _own_test_command(path: Path, test_command: str | None) -> str | None:
    chosen = _clean_command(test_command)
    if chosen is not None:
        return chosen
    return _clean_command(_detect_test_command(path))


def _readable_protocol(protocol_file: Path) -> bool:
    try:
        text = protocol_file.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except (OSError, UnicodeError, yaml.YAMLError, ValueError):
        return False
    return isinstance(data, dict)


def _protocol_data(text: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _validators(data: dict[str, Any]) -> list[dict[str, Any]]:
    entries = data.get("validators")
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _validator_name(validator: dict[str, Any]) -> str | None:
    value = validator.get("validator_id") or validator.get("validator_type")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _phase_names(validators: list[dict[str, Any]], phase: str) -> tuple[str, ...]:
    names: list[str] = []
    for validator in validators:
        current = validator.get("evaluation_phase") or "pre_execute"
        if current != phase:
            continue
        name = _validator_name(validator)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _quality_command(validators: list[dict[str, Any]]) -> str | None:
    for validator in validators:
        if validator.get("validator_id") != "quality" and validator.get("validator_type") != "quality":
            continue
        tooling = validator.get("tooling")
        if isinstance(tooling, dict):
            command = _clean_command(tooling.get("test_command"))
            if command:
                return command
    return None


def _delivery(data: dict[str, Any]) -> str:
    execution = data.get("execution")
    if isinstance(execution, dict):
        value = execution.get("delivery")
        if isinstance(value, str) and value.strip():
            return value.strip()
    modes = data.get("modes")
    if isinstance(modes, list):
        for mode in modes:
            if isinstance(mode, dict) and mode.get("mode_id") == "producer":
                value = mode.get("delivery")
                if isinstance(value, str) and value.strip():
                    return value.strip()
        for mode in modes:
            if isinstance(mode, dict):
                value = mode.get("delivery")
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return "local_merge"


def _agreement_sentence(delivery: str) -> str:
    actions = {
        "local_merge": "merge into main on this computer",
        "push_branch": "push the branch to its remote",
        "change_request": "open a change request for review",
        "leave_unmerged": "leave the work on its branch for you to merge",
    }
    return f"When the checks all agree, {actions.get(delivery, f'use {delivery} delivery')}."


def _describe_protocol_text(
    text: str,
    *,
    kind: str,
    source: str,
    test_command: str | None,
    editable: bool,
) -> HouseRules:
    data = _protocol_data(text)
    validators = _validators(data)
    protocol_command = _quality_command(validators)
    chosen_command = _clean_command(test_command) or protocol_command
    policy = data.get("disagreement_policy")
    agreement_policy = policy.strip() if isinstance(policy, str) and policy.strip() else "unanimous"
    delivery = _delivery(data)
    return HouseRules(
        kind=kind,
        protocol_source=source,
        before_code=_phase_names(validators, "pre_execute"),
        after_code=_phase_names(validators, "post_execute"),
        test_command=chosen_command,
        test_command_editable=editable,
        agreement_policy=agreement_policy,
        delivery=delivery,
        when_all_agree=_agreement_sentence(delivery),
    )


def _rules_for(
    kind: str,
    path: Path,
    starter: str | None,
    test_command: str | None,
) -> HouseRules:
    protocol_file = path / ".snodo" / "protocol.yml"
    if protocol_file.is_file():
        try:
            text = protocol_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            text = None
        if text is not None:
            return _describe_protocol_text(
                text,
                kind=kind,
                source="existing",
                test_command=None,
                editable=False,
            )
    if kind == "starter" and starter:
        return _describe_protocol_text(
            read_starter_protocol(),
            kind=kind,
            source="starter",
            test_command=None,
            editable=False,
        )
    chosen = _own_test_command(path, test_command)
    return _describe_protocol_text(
        PROTOCOL_TEMPLATES["solo"],
        kind=kind,
        source="solo",
        test_command=chosen,
        editable=True,
    )


def _trust_belongs_to(memory: StartMemory, path: Path) -> bool:
    if not memory.trusted_project:
        return False
    try:
        remembered = Path(memory.trusted_project).expanduser().resolve()
        current = path.resolve()
    except (OSError, RuntimeError):
        remembered = Path(memory.trusted_project).expanduser()
        current = path
    return remembered == current


def _clear_trust(path: Path, home: str | Path | None) -> None:
    memory = load_start(home)
    if memory.trusted_project is None and memory.trusted_fingerprint is None:
        return
    if not _trust_belongs_to(memory, path):
        return
    save_start(
        replace(memory, trusted_project=None, trusted_fingerprint=None),
        home,
    )


def _remembered_starter(path: Path, home: str | Path | None) -> tuple[bool, str | None]:
    memory = load_start(home)
    if not memory.project:
        return False, None
    try:
        remembered = Path(memory.project).expanduser().resolve()
    except (OSError, RuntimeError):
        return False, None
    if remembered != path.resolve():
        return False, None
    return True, memory.starter


def _resolve_choice(
    project: ProjectChoice | str | Path,
    starter_id: str | None,
    home: str | Path | None,
) -> tuple[str, Path, str | None]:
    if isinstance(project, ProjectChoice):
        return project.kind, Path(project.path), project.starter
    path = Path(project).expanduser()
    if not path.exists() or not path.is_dir():
        raise ProjectStepError(f"The folder {path} does not exist.")
    path = path.resolve()
    if starter_id:
        return "starter", path, starter_id
    matched, remembered = _remembered_starter(path, home)
    if matched and remembered:
        return "starter", path, remembered
    return "own", path, None


def describe_house_rules(
    project: ProjectChoice | str | Path,
    *,
    test_command: str | None = None,
    starter_id: str | None = None,
    home: str | Path | None = None,
) -> HouseRules:
    """Describe the house rules that setup would write, without writing."""
    kind, path, starter = _resolve_choice(project, starter_id, home)
    return _rules_for(kind, path, starter, test_command)


def _gitignore_has_uncommitted_changes(folder: Path) -> bool:
    result = _git(
        folder,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--",
        ".gitignore",
        check=False,
    )
    return bool(result is not None and result.returncode == 0 and result.stdout.strip())


def _head(folder: Path) -> str | None:
    result = _git(folder, "rev-parse", "--verify", "HEAD", check=False)
    if result is None or result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _undo_init_gitignore_commit(folder: Path, head_before: str | None) -> None:
    if head_before is None:
        return
    head_after = _head(folder)
    if head_after is None or head_after == head_before:
        return
    _git(folder, "reset", "--soft", head_before)
    _git(folder, "reset", head_before, "--", ".gitignore")


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(folder: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str] | None:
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
        if check:
            raise ProjectStepError(f"Could not run git {args[0]}: {exc}") from exc
        return None
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        raise ProjectStepError(f"git {args[0]} failed: {detail}")
    return result


def _changed_paths(folder: Path) -> tuple[str, ...]:
    result = _git(folder, "status", "--porcelain", "--untracked-files=all", check=False)
    if result is None or result.returncode != 0:
        return ()
    paths: list[str] = []
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        if entry.startswith('"') and entry.endswith('"') and len(entry) >= 2:
            entry = entry[1:-1]
        if entry and entry not in paths:
            paths.append(entry)
    return tuple(sorted(paths))


def _needs_commit(folder: Path, relative: str) -> bool:
    path = folder / relative
    if not path.exists():
        return False
    tracked = _git(folder, "ls-files", "--error-unmatch", "--", relative, check=False)
    if tracked is None or tracked.returncode != 0:
        return True
    diff = _git(folder, "diff", "--quiet", "HEAD", "--", relative, check=False)
    return diff is None or diff.returncode != 0


def _run_init(folder: Path, test_command: str | None) -> None:
    command = [sys.executable, "-m", "snodo", "init", "--template", "solo", "--yes"]
    if test_command:
        command.extend(["--test-command", test_command])
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell; runs this interpreter
            command,
            cwd=str(folder),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=INIT_TIMEOUT_SECONDS,
            check=False,
            env=_git_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProjectStepError(f"Could not run snodo init: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        last_line = detail.splitlines()[-1] if detail else f"exit {result.returncode}"
        raise ProjectStepError(f"snodo init failed: {last_line}")


def _commit_files(folder: Path, relatives: list[str]) -> str | None:
    if not relatives:
        return None
    _git(folder, "add", "-f", "--", *relatives)
    result = _git(folder, "commit", "-m", HOUSE_RULES_COMMIT_MESSAGE, "--", *relatives, check=False)
    if result is None or result.returncode != 0:
        detail = ""
        if result is not None:
            detail = (result.stderr or result.stdout).strip()
        raise ProjectStepError(
            f"Could not commit house rules: {detail or 'git commit failed'}"
        )
    head = _git(folder, "rev-parse", "HEAD", check=False)
    if head is None or head.returncode != 0:
        return None
    return head.stdout.strip() or None


def set_up_house_rules(
    project: ProjectChoice | str | Path,
    *,
    trusted: bool = False,
    test_command: str | None = None,
    starter_id: str | None = None,
    home: str | Path | None = None,
) -> HouseRulesResult:
    """Put house rules in place after the trust question was answered yes."""
    kind, path, starter = _resolve_choice(project, starter_id, home)
    rules = _rules_for(kind, path, starter, test_command)
    protocol_file = path / ".snodo" / "protocol.yml"

    if protocol_file.exists():
        readable = _readable_protocol(protocol_file)
        if trusted and readable:
            memory = load_start(home)
            save_start(
                replace(
                    memory,
                    trusted_project=str(path),
                    trusted_fingerprint=protocol_fingerprint(path),
                ),
                home,
            )
            sentence = "This project already has a protocol, so it was kept as it is."
        elif not trusted:
            _clear_trust(path, home)
            sentence = (
                "This project already has a protocol, so it was kept as it is. "
                "Nothing was remembered: the trust question was answered no."
            )
        else:
            sentence = "This project already has a protocol, so it was kept as it is."
        return HouseRulesResult(
            project=str(path),
            protocol_path=str(protocol_file),
            set_up=False,
            kept_existing=True,
            trusted=bool(trusted),
            written_files=(),
            committed=False,
            commit=None,
            left_alone=_changed_paths(path),
            rules=rules,
            sentence=sentence,
        )

    if not trusted:
        _clear_trust(path, home)
        return HouseRulesResult(
            project=str(path),
            protocol_path=str(protocol_file),
            set_up=False,
            kept_existing=False,
            trusted=False,
            written_files=(),
            committed=False,
            commit=None,
            left_alone=_changed_paths(path),
            rules=rules,
            sentence=(
                "Nothing was written: house rules are set up only after the "
                "trust question is answered yes, so nothing was remembered."
            ),
        )

    gitignore_dirty = _gitignore_has_uncommitted_changes(path)
    head_before = _head(path) if gitignore_dirty else None
    chosen_command = None if kind == "starter" else _own_test_command(path, test_command)
    _run_init(path, chosen_command)
    if gitignore_dirty:
        _undo_init_gitignore_commit(path, head_before)
    if kind == "starter":
        protocol_file.write_text(read_starter_protocol(), encoding="utf-8")

    candidates = [".snodo/protocol.yml"]
    if not gitignore_dirty:
        candidates.append(".gitignore")
    to_commit = [relative for relative in candidates if _needs_commit(path, relative)]
    commit = _commit_files(path, to_commit) if to_commit else None

    return HouseRulesResult(
        project=str(path),
        protocol_path=str(protocol_file),
        set_up=True,
        kept_existing=False,
        trusted=True,
        written_files=tuple(to_commit),
        committed=commit is not None,
        commit=commit,
        left_alone=_changed_paths(path),
        rules=rules,
        sentence=f"House rules are in place at {protocol_file}.",
    )
