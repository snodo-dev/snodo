"""Resolve and pin the base branch at the launch of a run.

The launch option and protocol field choose a base once; the resolved value is
pinned in the process environment so child processes inherit it for the whole
run. The worktree outcome helpers at the bottom were moved here from run_cmd.py
to keep that module within its file-length budget, with no behaviour change.
"""

import os
import subprocess
from pathlib import Path
from typing import Optional

from git.exc import NoSuchPathError

from snodo.cli.commands import followup, load_protocol
from snodo.tools.git import (
    BASE_BRANCH_ENV,
    pin_base_branch,
    resolve_base_branch_to_pin,
)


class LaunchBaseError(Exception):
    """A launch base choice that cannot be reconciled with the run."""


def _protocol_base_branch(project_root, args, protocol) -> Optional[str]:
    """Return the protocol's ``execution.base_branch`` when it is a string."""
    if protocol is None:
        path_value = getattr(args, "protocol", None)
        if not path_value:
            return None
        protocol_path = Path(path_value)
        if not protocol_path.is_absolute():
            protocol_path = Path(project_root) / protocol_path
        if not protocol_path.is_file():
            return None
        protocol = load_protocol(protocol_path)
    execution = getattr(protocol, "execution", None)
    value = getattr(execution, "base_branch", None)
    return value if isinstance(value, str) and value else None


def pin_launch_base(project_root, args, protocol=None) -> str:
    """Resolve and pin the base for this run, returning the line to print.

    The launch option wins over the protocol field, which wins over the default
    resolution. A pin already in the environment is kept without resolving it
    again; an option that conflicts with it is refused. Resolution errors from
    the git helper propagate with the helper's message.
    """
    option = getattr(args, "base_branch", None)
    if not isinstance(option, str) or not option:
        option = None

    pinned = os.environ.get(BASE_BRANCH_ENV, "")
    if pinned:
        if option and option != pinned:
            raise LaunchBaseError(
                f"Base branch option {option!r} conflicts with the base already "
                f"pinned for this run ({pinned!r})."
            )
        return f"Base branch pinned: {pinned}"

    protocol_value = None
    if option is None:
        protocol_value = _protocol_base_branch(project_root, args, protocol)
    requested = option or protocol_value
    try:
        resolved = resolve_base_branch_to_pin(str(project_root), requested)
    except NoSuchPathError as e:
        if requested:
            raise LaunchBaseError(
                f"Could not resolve base {requested!r}: project root does not exist: {project_root}"
            ) from e
        resolved = "main"
    pin_base_branch(resolved)
    return f"Base branch pinned: {resolved}"


def restore_launch_base(previous: Optional[str]) -> None:
    """Restore the environment pin to *previous* after a command returns."""
    if previous is None:
        os.environ.pop(BASE_BRANCH_ENV, None)
    else:
        os.environ[BASE_BRANCH_ENV] = previous


def _print_worktree_retained(project_root, task, worktree_path_val, plan_name: Optional[str] = None) -> None:
    """Tell the user where the retained worktree is and how to inspect/remove it."""
    from snodo.cli.commands.retry_workspace import workspace_identity
    from snodo.infrastructure.worktree import _task_identity
    spec_for_branch = getattr(task, "root_spec", None) or task.spec
    try:
        result = subprocess.run(  # noqa: S603 - fixed git subcommand; worktree path is internal
            ["git", "-C", str(worktree_path_val), "symbolic-ref", "--quiet", "--short", "HEAD"],  # noqa: S607 - git is the required repository tool
            capture_output=True, text=True, check=True,
        )
        branch = result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        _, branch = _task_identity(project_root, task.id, spec_for_branch, plan_name)
    print()
    print(f"Worktree preserved for inspection: {worktree_path_val}")
    print(f"  Branch: {branch}")
    print(f"  Inspect: {followup.task_inspect(task.id)}")
    print(f"  List/remove: snodo worktree list / snodo worktree remove {workspace_identity(task.id, worktree_path_val)}")


def _auto_merge_block_reason(protocol, mode, closure_tree, worktree_path_val, worktree_degraded, project_root: Optional[str] = None, task: Optional[object] = None, plan_name: Optional[str] = None):
    """Return None when the branch should be merged, else the reason it will not be.

    Tests the three conditions in order and names the first that blocks the
    merge: auto-merge not enabled for this mode (protocol + mode override), the
    closure not genuinely resolved, and isolation degraded (no worktree was
    created — the work is already in the working tree, so there is no branch to
    merge). Used by both the decision (``_should_auto_merge``) and the loud
    report of a resolved-but-unmerged branch, so the reason a run shows is the
    same reason the decision used.
    """
    if os.environ.get("SNODO_BENCHMARK") == "1" or not getattr(protocol, "auto_merge_enabled", lambda _m: False)(mode):
        return f"auto-merge not enabled for mode '{mode}'"
    if closure_tree is None or closure_tree.outcome != "resolved":
        return "closure not resolved"
    if worktree_degraded:
        return "isolation degraded (no task worktree — work is in the working tree)"
    if not worktree_path_val:
        return "no task worktree (work is in the working tree)"
    if project_root and task:
        from snodo.cli.commands.retry_workspace import workspace_identity
        from snodo.infrastructure.worktree import task_branch_has_no_changes
        spec = getattr(task, "root_spec", None) or getattr(task, "spec", "")
        if task_branch_has_no_changes(project_root, workspace_identity(task.id, worktree_path_val), spec, plan_name):
            return "no changes on task branch"
    return None


def _should_auto_merge(protocol, mode, closure_tree, worktree_path_val, worktree_degraded, project_root: Optional[str] = None, task: Optional[object] = None, plan_name: Optional[str] = None) -> bool:
    """Decide whether a completed task's branch should be merged."""
    return _auto_merge_block_reason(
        protocol, mode, closure_tree, worktree_path_val, worktree_degraded,
        project_root=project_root, task=task,
        plan_name=plan_name,
    ) is None
