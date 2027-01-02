"""Retry workspace selection and durable starting-point evidence.

A fresh checkout has a separate workspace identity. No directory is moved,
reset, or removed, including directories not registered as project worktrees.
The logical task identity (and therefore plan/retry history) stays unchanged.
"""

import json
import logging
import os
import secrets
from pathlib import Path

from snodo.infrastructure.state import atomic_update_json
from snodo.infrastructure import worktree

_logger = logging.getLogger(__name__)


_TASK_PLAN_KEYS = ("plan_name", "task_plan", "plan")
_RECORDED_BASE_KEYS = ("base_branch", "base")

_IGNORED_REPORT_LIMIT = 5
_IGNORED_STATUS_TIMEOUT_SECONDS = 0.75
_ROUTINE_IGNORED_DIR_NAMES = frozenset({
    ".venv", "venv", "virtualenv", ".virtualenv", "env", ".env",
    "node_modules",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".pytype", ".pyre", ".cache", ".tox", ".nox", ".hypothesis",
    ".ipynb_checkpoints", ".eggs", "htmlcov", ".nyc_output",
    ".parcel-cache", ".next", ".nuxt", ".svelte-kit", ".turbo",
    ".angular", ".dart_tool", ".pub-cache", ".gradle", ".terraform",
    ".snodo",
})


def _is_routine_ignored_entry(entry):
    """Return whether an ignored path is an ordinary project/tool folder."""
    is_directory = entry.endswith("/")
    parts = [part for part in entry.rstrip("/").split("/") if part]
    if not parts:
        return False
    checked = parts if is_directory else parts[:-1]
    for part in checked:
        if part in _ROUTINE_IGNORED_DIR_NAMES or part.endswith(".egg-info"):
            return True
    name = parts[-1]
    if is_directory:
        return name.endswith(".egg-info")
    return name in {".DS_Store", "Thumbs.db"}


def _ignored_workspace_entries(path):
    """List ignored files and folders in *path*, or ``[]`` when git cannot tell."""
    from snodo.tools.git import open_repo

    try:
        with open_repo(str(path), search_parent_directories=False) as repo:
            raw = repo.git.status(
                "--porcelain",
                "-z",
                "--ignored=matching",
                "--untracked-files=normal",
                kill_after_timeout=_IGNORED_STATUS_TIMEOUT_SECONDS,
            )
    except Exception as exc:
        _logger.debug("Could not list ignored workspace files in %s: %s", path, exc)
        return []
    entries = []
    for record in raw.split("\0"):
        if not record.startswith("!! "):
            continue
        entry = record[3:]
        if entry and not _is_routine_ignored_entry(entry):
            entries.append(entry)
    return sorted(dict.fromkeys(entries))


def _print_ignored_workspace_notice(path):
    entries = _ignored_workspace_entries(path)
    if not entries:
        return
    shown = entries[:_IGNORED_REPORT_LIMIT]
    remaining = len(entries) - len(shown)
    listing = ", ".join(shown)
    if remaining:
        listing += f" and {remaining} more"
    print(
        "  Workspace has git-ignored files or folders from an earlier attempt: "
        f"{listing}. A fresh workspace has none of them."
    )


def _read_json_dict(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _base_from_record(data):
    if not isinstance(data, dict):
        return None
    for key in _RECORDED_BASE_KEYS:
        value = data.get(key)
        if value:
            return str(value)
    return None


def _recorded_queue_base(project_root, plan_name):
    root = Path(project_root)
    queues_data = _read_json_dict(root / ".snodo" / "queues.json")
    queues = queues_data.get("queues")
    names = []
    if isinstance(queues, dict):
        for name, plans in queues.items():
            if isinstance(plans, list) and plan_name in plans:
                names.append(str(name))
    bases = []
    for name in names:
        data = _read_json_dict(root / ".snodo" / "queue-integration" / f"{name}.json")
        base = _base_from_record(data)
        if base:
            bases.append(base)
    if names:
        unique = list(dict.fromkeys(bases))
        return unique[0] if len(unique) == 1 else None
    queue_dir = root / ".snodo" / "queue-integration"
    try:
        paths = sorted(queue_dir.glob("*.json"))
    except OSError:
        return None
    for path in paths:
        base = _base_from_record(_read_json_dict(path))
        if base:
            bases.append(base)
    unique = list(dict.fromkeys(bases))
    return unique[0] if len(unique) == 1 else None


def _recorded_plan_base(project_root, plan_name):
    if not plan_name:
        return None
    status_path = Path(project_root) / ".snodo" / "plans" / plan_name / "status.json"
    status = _read_json_dict(status_path)
    base = _base_from_record(status.get("integration"))
    if base:
        return base
    return _recorded_queue_base(project_root, plan_name)


def _plan_name_for_task(project_root, task_id, hints=()):
    for hint in hints:
        if isinstance(hint, dict):
            for key in _TASK_PLAN_KEYS:
                value = hint.get(key)
                if isinstance(value, str) and value:
                    return value
        elif hint is not None:
            for key in _TASK_PLAN_KEYS:
                value = getattr(hint, key, None)
                if isinstance(value, str) and value:
                    return value
    if task_id:
        state = _read_state(project_root, task_id)
        for key in _TASK_PLAN_KEYS:
            value = state.get(key)
            if isinstance(value, str) and value:
                return value
        try:
            from snodo.task_runs import task_runs
            for row in task_runs(project_root, task_id):
                value = row.get("plan_name")
                if isinstance(value, str) and value:
                    return value
        except Exception as exc:
            _logger.debug("Could not inspect task runs for plan lookup: %s", exc)
        plans_dir = Path(project_root) / ".snodo" / "plans"
        try:
            plan_dirs = sorted(p for p in plans_dir.iterdir() if p.is_dir())
        except OSError:
            plan_dirs = []
        matches = []
        for plan_dir in plan_dirs:
            status = _read_json_dict(plan_dir / "status.json")
            tasks = status.get("tasks")
            if isinstance(tasks, dict) and task_id in tasks:
                matches.append(plan_dir.name)
        if len(matches) == 1:
            return matches[0]
    return None


def _recorded_plan_branch(project_root, plan_name):
    """Return the plan's integration branch name, when the plan has one."""
    if not plan_name:
        return None
    status_path = Path(project_root) / ".snodo" / "plans" / plan_name / "status.json"
    status = _read_json_dict(status_path)
    integration = status.get("integration")
    if isinstance(integration, dict):
        branch = integration.get("branch")
        if isinstance(branch, str) and branch:
            return branch
    try:
        from snodo.infrastructure.worktree import _name_component

        return f"plan/{_name_component(plan_name)}/integration"
    except Exception as exc:
        _logger.debug("Could not derive plan integration branch: %s", exc)
        return None


def _ref_resolves(project_root, ref):
    if not ref:
        return False
    try:
        from snodo.tools.git import open_repo

        with open_repo(str(project_root)) as repo:
            repo.commit(ref)
        return True
    except Exception:
        return False


def recorded_base_for_plan(project_root, plan_name=None, task_id=None, hints=()):
    """Return a plan's recorded base unless this process has a launch pin."""
    from snodo.tools.git import BASE_BRANCH_ENV

    if os.environ.get(BASE_BRANCH_ENV, ""):
        return None
    if not plan_name:
        plan_name = _plan_name_for_task(project_root, task_id, hints)
    return _recorded_plan_base(project_root, plan_name)


def resolve_retry_base(project_root, *, base=None, plan_name=None, task_id=None, hints=()):
    """Choose the target base, preferring an explicit target or environment pin."""
    from snodo.tools.git import BASE_BRANCH_ENV, is_commit_sha, resolve_base_branch

    if base:
        return base
    if os.environ.get(BASE_BRANCH_ENV, ""):
        return resolve_base_branch(project_root)
    if not plan_name:
        plan_name = _plan_name_for_task(project_root, task_id, hints)
    recorded = recorded_base_for_plan(
        project_root, plan_name=plan_name, task_id=task_id, hints=hints,
    )
    if recorded and is_commit_sha(recorded):
        return recorded
    integration = _recorded_plan_branch(project_root, plan_name)
    if integration and _ref_resolves(project_root, integration):
        return integration
    return recorded or resolve_base_branch(project_root)


def _merge_target_for_attempt(project_root, *, plan_name, base, task_id, hints=()):
    """Return the branch or commit an existing task branch should catch up to.

    A task in a plan catches up to the plan's integration branch. Without a
    plan it catches up to its base branch. A base pinned to one commit never
    moves, so there is nothing to merge and ``None`` is returned.
    """
    from snodo.tools.git import BASE_BRANCH_ENV, is_commit_sha, resolve_base_branch

    if base:
        if is_commit_sha(base):
            return None
        effective = base
    elif os.environ.get(BASE_BRANCH_ENV, ""):
        effective = resolve_base_branch(project_root)
        if is_commit_sha(effective):
            return None
    else:
        recorded = recorded_base_for_plan(
            project_root, plan_name=plan_name, task_id=task_id, hints=hints,
        )
        if recorded and is_commit_sha(recorded):
            return None
        integration = _recorded_plan_branch(project_root, plan_name)
        if integration and _ref_resolves(project_root, integration):
            return integration
        effective = recorded or resolve_base_branch(project_root)
        if is_commit_sha(effective):
            return None
    if plan_name:
        integration = _recorded_plan_branch(project_root, plan_name)
        if integration and _ref_resolves(project_root, integration):
            return integration
    return effective


def _existing_task_workspace(project_root, task_id, spec, plan_name, explicit_path):
    """Return the checkout an attempt will continue in, or ``None`` for a new one."""
    if explicit_path:
        path = Path(explicit_path)
        return path if path.exists() else None
    try:
        wt_path, _branch = worktree._task_identity(project_root, task_id, spec, plan_name)
    except Exception as exc:
        _logger.debug("Could not resolve existing task workspace: %s", exc)
        return None
    try:
        if wt_path.exists() and wt_path.resolve() in worktree._project_worktree_paths(project_root):
            return wt_path
    except Exception as exc:
        _logger.debug("Could not inspect existing task workspace %s: %s", wt_path, exc)
    return None


def _commit_uncommitted_attempt_work(repo):
    """Commit work left uncommitted by an earlier attempt before merging."""
    if not repo.is_dirty(untracked_files=True):
        return False
    repo.git.add("-A")
    if not repo.git.diff("--cached", "--name-only").strip():
        return False
    message = "WIP: preserve uncommitted work from earlier attempt"
    try:
        repo.index.commit(message)
    except Exception:
        from git import Actor

        actor = Actor("Snodo", "snodo@localhost")
        repo.index.commit(message, author=actor, committer=actor)
    return True


def _prepare_existing_workspace(project_root, path, merge_target):
    """Preserve uncommitted work, then merge *merge_target* into the checkout.

    Returns ``(outcome, commit_count, branch, merge_ref)`` where outcome is
    ``"merged"``, ``"up-to-date"``, ``"conflict"`` or ``"unreadable"``.
    """
    from snodo.tools.git import open_repo

    try:
        with open_repo(str(path), search_parent_directories=False) as repo:
            branch = repo.active_branch.name
            _commit_uncommitted_attempt_work(repo)
            if not merge_target or merge_target.startswith("-"):
                return "up-to-date", 0, branch, merge_target
            try:
                target_commit = repo.commit(merge_target)
            except Exception as exc:
                _logger.debug("Merge target %s is not resolvable: %s", merge_target, exc)
                return "up-to-date", 0, branch, merge_target
            if repo.is_ancestor(target_commit, repo.head.commit):
                return "up-to-date", 0, branch, merge_target
            count = int(repo.git.rev_list("--count", f"HEAD..{merge_target}"))
            if count <= 0:
                return "up-to-date", 0, branch, merge_target
            try:
                repo.git.merge("--no-edit", merge_target)
            except Exception:
                try:
                    repo.git.merge("--abort")
                except Exception as abort_exc:
                    _logger.debug("Could not abort conflicting merge: %s", abort_exc)
                return "conflict", count, branch, merge_target
            return "merged", count, branch, merge_target
    except Exception as exc:
        _logger.debug("Could not prepare existing task workspace %s: %s", path, exc)
        return "unreadable", 0, None, merge_target


def _start_fresh_after_conflict(project_root, task_id, spec, task, plan_name, kwargs,
                                old_branch, old_path, merge_ref):
    """Start from the current base after a conflict, keeping the old branch."""
    identity = f"{task_id}_fresh_{secrets.token_hex(10)}"
    kwargs.pop("existing_worktree_path", None)
    fresh_base = merge_ref or kwargs.get("base")
    if fresh_base:
        kwargs["base"] = fresh_base
    print(
        f"  Merge conflict from {merge_ref} into {old_branch}; fresh start: "
        f"workspace {identity}. Earlier work kept on branch {old_branch} at {old_path}."
    )
    if task is not None:
        task.root_spec = task.root_spec or task.spec
        task.spec += (
            f"\n\nEarlier attempt work preserved: merging {merge_ref} into branch "
            f"'{old_branch}' conflicted, so this attempt starts in a new workspace. "
            f"The earlier attempt's work remains on branch '{old_branch}' at {old_path}. "
            "Inspect that branch if you need it; do not discard it."
        )
    path = worktree.setup_for_task(project_root, identity, spec, **kwargs)
    if task is not None:
        record_origin(project_root, task, path, plan_name, kwargs.get("base"))
    return path


def _current_job(project_root):
    job_id = os.environ.get("SNODO_JOB_ID", "")
    if job_id.startswith("j_") and "/" not in job_id and "\\" not in job_id and ".." not in job_id:
        return _read_json_dict(Path(project_root) / ".snodo" / "jobs" / job_id / "task.json")
    return {}


def setup_attempt(project_root, task_id, spec, *, fresh_start=False, **kwargs):
    """Use the existing lifecycle, with a new workspace identity for fresh runs."""
    task = kwargs.pop("task", None)
    plan_name = kwargs.get("plan_name") or getattr(task, "plan_name", None)
    job = _current_job(project_root)
    if job.get("benchmark") is True:
        if (job.get("task_id") != task_id or not kwargs.get("existing_worktree_path")
                or job.get("worktree_path") != kwargs["existing_worktree_path"]):
            raise ValueError("Benchmark requires its pre-created worktree")
        # Never catch a benchmark checkout up to a live branch.
        from snodo.tools.git import BASE_BRANCH_ENV, is_commit_sha, open_repo

        path = kwargs.get("existing_worktree_path")
        base = job.get("base", "")
        if not is_commit_sha(base) or os.environ.get(BASE_BRANCH_ENV) != base or job.get("base_branch") != base:
            raise ValueError("Benchmark requires a pinned baseline commit")
        if not path:
            raise ValueError("Benchmark requires a pre-created worktree")

        def verify_checkout():
            with open_repo(str(path), search_parent_directories=False) as repo:
                if repo.head.commit != repo.commit(base) or repo.is_dirty(untracked_files=True):
                    raise ValueError("Benchmark worktree does not match its baseline")

        verify_checkout()
        path = worktree.setup_for_task(project_root, task_id, spec, **kwargs)
        verify_checkout()
        if task is not None:
            task.root_spec = task.root_spec or task.spec
            task.spec = (
                "BENCHMARK TRIAL: This work is never merged. Do not open an issue "
                "or send anything outside this machine, even if the ticket asks you to. "
                "Do not look for an existing solution in other branches or merge "
                "any branch into this workspace. Work only from the provided checkout.\n\n"
                + task.spec
            )
        return path
    if not kwargs.get("base"):
        recorded = recorded_base_for_plan(
            project_root, plan_name=plan_name, task_id=task_id,
            hints=(task,) if task is not None else (),
        )
        if recorded:
            kwargs["base"] = recorded
    if not fresh_start:
        # A fresh attempt can itself halt. Its next continuation must reuse
        # that checkout, not jump back to the older workspace beside it.
        state = _read_state(project_root, task_id)
        previous = state.get("worktree_path")
        identity = workspace_identity(task_id, previous)
        if (previous and identity != task_id
                and worktree.worktree_is_owned(project_root, identity, plan_name)
                and Path(previous).resolve() == worktree.worktree_path(
                    project_root, identity, plan_name
                ).resolve()):
            kwargs["existing_worktree_path"] = previous
        existing = _existing_task_workspace(
            project_root, task_id, spec, plan_name, kwargs.get("existing_worktree_path"),
        )
        merge_target = None
        if existing is not None:
            merge_target = _merge_target_for_attempt(
                project_root, plan_name=plan_name, base=kwargs.get("base"),
                task_id=task_id, hints=(task,) if task is not None else (),
            )
            outcome, count, branch, merged_ref = _prepare_existing_workspace(
                project_root, existing, merge_target,
            )
            if outcome == "conflict":
                return _start_fresh_after_conflict(
                    project_root, task_id, spec, task, plan_name, kwargs,
                    branch or "unknown", existing, merged_ref,
                )
            if outcome == "merged":
                print(
                    f"  Merged {count} commit{'s' if count != 1 else ''} "
                    f"from {merged_ref} into {branch}"
                )
            _print_ignored_workspace_notice(existing)
        path = worktree.setup_for_task(project_root, task_id, spec, **kwargs)
        if task is not None:
            record_origin(
                project_root, task, path, plan_name,
                merge_target or kwargs.get("base"),
            )
        return path
    identity = f"{task_id}_fresh_{secrets.token_hex(6)}"
    kwargs.pop("existing_worktree_path", None)
    print(
        f"  Fresh start: workspace {identity}. Previous attempt {task_id}: "
        "branch, worktree and records left untouched."
    )
    path = worktree.setup_for_task(project_root, identity, spec, **kwargs)
    if task is not None:
        record_origin(project_root, task, path, kwargs.get("plan_name"), kwargs.get("base"))
    return path


def workspace_identity(task_id, path):
    """Return the fresh workspace's lifecycle identity, or the ordinary task id."""
    name = Path(path).name if path else ""
    return name if name.startswith(f"{task_id}_fresh_") else task_id


def record_origin(project_root, task, path, plan_name=None, base=None):
    """Record the actual checkout before dispatch, and tell a continuing coder.

    Git ownership, not directory existence, determines whether work can be
    inherited. An unreadable checkout has unknown revision, not a made-up SHA.
    The root specification stays authoritative; the notice is execution context.
    """
    from snodo.tools.git import open_repo

    identity = workspace_identity(task.id, path)
    origin = {"starting_revision": None, "inherited_work": False, "starting_branch": None,
              "worktree_path": path}
    try:
        if path:
            with open_repo(str(path)) as repo:
                origin["starting_revision"] = repo.head.commit.hexsha
                origin["starting_branch"] = repo.active_branch.name
                if worktree.worktree_is_owned(project_root, identity, plan_name):
                    target = resolve_retry_base(
                        project_root, base=base,
                        plan_name=plan_name or getattr(task, "plan_name", None),
                        task_id=getattr(task, "id", None), hints=(task,),
                    )
                    origin["inherited_work"] = bool(
                        repo.git.rev_list(f"{target}..HEAD", max_count=1).strip()
                        or repo.is_dirty(untracked_files=True)
                    )
    except Exception as exc:
        _logger.debug("Could not inspect attempt starting point: %s", exc)

    if _current_job(project_root).get("benchmark") is not True:
        directory = Path(project_root) / ".snodo" / "tasks" / task.id
        atomic_update_json(directory, "state.json", lambda state: state.update(origin))
        job_id = os.environ.get("SNODO_JOB_ID")
        if job_id and os.environ.get("SNODO_PLAN_JOB") != "1":
            job_dir = Path(project_root) / ".snodo" / "jobs" / job_id
            if job_dir.is_dir():
                atomic_update_json(job_dir, "state.json", lambda state: state.update(origin))

    revision = origin["starting_revision"]
    if revision:
        print(f"  Starting revision: {revision}; inherited work: {origin['inherited_work']}")
    if origin["inherited_work"]:
        task.root_spec = task.root_spec or task.spec
        task.spec += (
            "\n\nContinuation of earlier attempt work: this workspace already "
            f"carries work on {origin['starting_branch']} at {revision}. "
            "The earlier attempt may have halted before its work passed validation. "
            "Inspect and continue that work rather than reproducing it."
        )
    return origin


def _read_state(project_root, task_id):
    try:
        state = json.loads((Path(project_root) / ".snodo" / "tasks" / task_id / "state.json").read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def read_origin(project_root, task_id):
    """Read starting-point evidence without inferring it from today's branch."""
    state = _read_state(project_root, task_id)
    return {key: state[key] for key in ("starting_revision", "inherited_work", "starting_branch") if key in state}


def print_origin(origin):
    """Render recorded origin facts, including an explicit no-inheritance answer."""
    if origin:
        print(f"  Starting revision: {origin.get('starting_revision') or 'unknown'}")
        print(f"  Inherited work: {origin.get('inherited_work', False)}")
        if origin.get("starting_branch"):
            print(f"  Starting branch: {origin['starting_branch']}")


def attempt_workspace_facts(task, path):
    """Return the branch and lifecycle identity for an attempted workspace."""
    from snodo.infrastructure.worktree import task_worktree_branch

    branch = task_worktree_branch(path) if path else None
    return branch, workspace_identity(task.id, path)




def _persist_job_task_id(job_dir: Path, task_id: str) -> None:
    """Persist the resolved task identity without exposing partial task JSON."""
    task_json_path = job_dir / "task.json"
    if not task_json_path.exists():
        return
    try:
        from snodo.infrastructure.state import atomic_update_json

        atomic_update_json(
            job_dir, "task.json",
            lambda data: data.update(task_id=task_id), strict=True,
        )
    except Exception as e:
        _logger.warning(
            "Could not persist task_id into %s for retry lookup: %s",
            task_json_path, e,
        )
