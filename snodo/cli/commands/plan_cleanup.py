"""Remove a finished plan's worktrees once its work is on the base branch."""

import json
import logging
import re
from pathlib import Path

from snodo.infrastructure.worktree import (
    _base_ref, _name_component, _project_worktree_paths, merge_lock, worktree_dir,
)
from snodo.tools.git import is_commit_sha, open_repo

_logger = logging.getLogger(__name__)

_ATTEMPT_SUFFIX = re.compile(r"(?:_fresh_(?:j_)?[0-9a-f]+|_fix_[0-9]+)$")


def _entry_status(entry):
    return entry.get("status") if isinstance(entry, dict) else entry


def _plan_task_ids(plan_data, tasks_status):
    task_ids = {
        str(task_id)
        for wave in plan_data.get("waves", [])
        for task_id in wave.get("tasks", [])
    }
    task_ids.update(tasks_status)
    return task_ids


def _all_tasks_completed(plan_data, tasks_status):
    task_ids = _plan_task_ids(plan_data, tasks_status)
    if not task_ids:
        return False
    return all(_entry_status(tasks_status.get(task_id)) == "completed" for task_id in task_ids)


def _task_worktree_leaf(leaf, task_ids):
    if leaf == "integration" or leaf in task_ids:
        return True
    name = leaf
    while match := _ATTEMPT_SUFFIX.search(name):
        name = name[:match.start()]
    return name in task_ids


def _registered_plan_worktrees(project_root, plan_name, task_ids):
    container = worktree_dir(project_root).resolve()
    plan_component = _name_component(plan_name)
    found = []
    for path in _project_worktree_paths(project_root):
        try:
            relative = path.resolve().relative_to(container)
        except ValueError:
            continue
        parts = relative.parts
        if len(parts) == 2 and parts[0] == plan_component:
            leaf = parts[1]
        elif len(parts) == 3 and parts[1] == plan_component:
            leaf = parts[2]
        else:
            continue
        if _task_worktree_leaf(leaf, task_ids):
            found.append(path)
    return sorted(set(found), key=str)


def _recorded_integration(project_root, plan_name):
    path = Path(project_root) / ".snodo" / "plans" / plan_name / "status.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    integration = data.get("integration") if isinstance(data, dict) else None
    return integration if isinstance(integration, dict) else {}


def _integration_is_on_base(project_root, integration_branch, base_ref):
    if not integration_branch:
        return False
    try:
        base = _base_ref(project_root, base_ref)
        if is_commit_sha(base):
            return False
        with open_repo(str(project_root)) as repo:
            if base not in repo.heads or integration_branch not in repo.heads:
                return False
            return bool(repo.is_ancestor(
                repo.commit(integration_branch), repo.commit(base),
            ))
    except Exception as exc:
        _logger.debug("Could not check whether plan integration is on base: %s", exc)
        return False


def _worktree_keep_reason(path):
    try:
        with open_repo(str(path), search_parent_directories=False) as repo:
            if str(repo.git.status("--porcelain")).strip():
                return "uncommitted changes"
            try:
                repo.commit("HEAD")
            except Exception:
                return "no commits"
            unreferenced = str(
                repo.git.rev_list("--count", "HEAD", "--not", "--branches")
            ).strip()
            if int(unreferenced or "0") > 0:
                return "commits on no branch"
            return None
    except Exception as exc:
        return "cannot inspect: " + " ".join(str(exc).split())


def cleanup_finished_plan_worktrees(
    project_root, plan_name, plan_data, tasks_status,
    integration_branch=None, base_ref=None,
):
    """Remove plan worktrees when every ticket is complete and merged to base.

    Only worktrees registered to this project under this plan's directory are
    candidates. Branches and commits are never changed. A dirty worktree or
    one holding commits on no branch is kept and named; a removal failure is
    reported in one line and never fails the plan.
    """
    try:
        statuses = {str(key): value for key, value in (tasks_status or {}).items()}
        data = plan_data if isinstance(plan_data, dict) else {}
        if not _all_tasks_completed(data, statuses):
            return []
        recorded = _recorded_integration(project_root, plan_name)
        branch = integration_branch or recorded.get("branch") or (
            f"plan/{_name_component(plan_name)}/integration"
        )
        target = base_ref if base_ref is not None else recorded.get("base_branch")
        if not _integration_is_on_base(project_root, branch, target):
            return []
        task_ids = _plan_task_ids(data, statuses)
        candidates = _registered_plan_worktrees(project_root, plan_name, task_ids)
    except Exception as exc:
        _logger.debug("Could not plan worktree cleanup for %s: %s", plan_name, exc)
        return []

    removed = []
    for path in candidates:
        reason = _worktree_keep_reason(path)
        if reason is not None:
            print(f"Keeping worktree {path}: {reason}")
            continue
        try:
            with merge_lock(str(project_root)):
                with open_repo(str(project_root)) as repo:
                    repo.git.worktree("remove", "--force", str(path))
            removed.append(str(path))
        except Exception as exc:
            detail = " ".join(str(exc).split())
            print(f"Could not remove worktree {path}: {detail}")
    return removed


def ensure_plan_integration_worktree(project_root, plan_name, integration_branch):
    """Recreate a plan's integration worktree when its branch still exists."""
    if not integration_branch:
        return None
    path = worktree_dir(project_root) / _name_component(plan_name) / "integration"
    if path.exists():
        return path
    with merge_lock(str(project_root)):
        with open_repo(str(project_root)) as repo:
            if integration_branch not in repo.heads:
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            repo.git.worktree("add", str(path), integration_branch)
    return path
