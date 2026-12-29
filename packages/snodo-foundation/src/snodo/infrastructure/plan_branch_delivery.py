"""Read-only delivery status for plan integration branches."""

import json
from pathlib import Path
from typing import Dict

from snodo.tools.git import open_repo


IN_MAIN = "in_main"
NOT_IN_MAIN = "not_in_main"
NO_BRANCH = "no_branch"


def _existing_refs(repo) -> set[str]:
    """Read local and origin refs in one git call."""
    output = repo.git.show_ref(with_exceptions=False)
    if not output:
        return set()
    return {line.split(" ", 1)[1] for line in output.splitlines() if " " in line}


def _merged_refs(repo) -> set[str]:
    """Read refs contained in HEAD in one git call."""
    output = repo.git.for_each_ref(
        "--format=%(refname)", "--merged=HEAD", "refs/heads", "refs/remotes/origin",
        with_exceptions=False,
    )
    return set(output.splitlines()) if output else set()


def _entry_status(entry: object):
    if isinstance(entry, dict):
        return entry.get("status")
    return entry


def _has_tasks_without_completed(tasks: object) -> bool:
    if isinstance(tasks, dict):
        entries = list(tasks.values())
    elif isinstance(tasks, list):
        entries = tasks
    else:
        return False
    if not entries:
        return False
    return not any(_entry_status(entry) == "completed" for entry in entries)


def _status_for_branch(
    branch: object, refs: set[str], merged: set[str], tasks: object = None,
) -> str:
    if not isinstance(branch, str) or not branch:
        return NO_BRANCH
    local_ref = f"refs/heads/{branch}"
    remote_ref = f"refs/remotes/origin/{branch}"
    if local_ref in refs:
        branch_ref = local_ref
    elif remote_ref in refs:
        branch_ref = remote_ref
    else:
        return NO_BRANCH
    if branch_ref not in merged:
        return NOT_IN_MAIN
    if _has_tasks_without_completed(tasks):
        return NOT_IN_MAIN
    return IN_MAIN


def _plan_status(plans_path: Path, plan_name: str) -> dict:
    try:
        with (plans_path / plan_name / "status.json").open(encoding="utf-8") as status_file:
            data = json.load(status_file)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _branch_from_status(status: dict):
    integration = status.get("integration")
    return integration.get("branch") if isinstance(integration, dict) else None


def _plan_branch(plans_path: Path, plan_name: str):
    return _branch_from_status(_plan_status(plans_path, plan_name))


def _plan_delivery(repo, plans_path: Path, plan_name: str) -> str:
    """Determine whether a plan's integration tip is contained in HEAD."""
    try:
        status = _plan_status(plans_path, plan_name)
        return _status_for_branch(
            _branch_from_status(status), _existing_refs(repo), _merged_refs(repo), status.get("tasks"),
        )
    except Exception:
        return NO_BRANCH


def plan_delivery(project_path, plan_name: str) -> str:
    """Return the current Git delivery status for one plan."""
    try:
        with open_repo(str(project_path)) as repo:
            return _plan_delivery(repo, Path(project_path) / ".snodo" / "plans", plan_name)
    except Exception:
        return NO_BRANCH


def plans_delivery(project_path) -> Dict[str, str]:
    """Return delivery status for each plan folder with a fixed number of git calls."""
    plans_path = Path(project_path) / ".snodo" / "plans"
    try:
        plan_names = sorted(path.name for path in plans_path.iterdir() if path.is_dir())
    except OSError:
        return {}
    statuses = {name: _plan_status(plans_path, name) for name in plan_names}
    try:
        with open_repo(str(project_path)) as repo:
            refs = _existing_refs(repo)
            merged = _merged_refs(repo)
            return {
                name: _status_for_branch(
                    _branch_from_status(statuses[name]), refs, merged, statuses[name].get("tasks"),
                )
                for name in plan_names
            }
    except Exception:
        return {name: NO_BRANCH for name in plan_names}
