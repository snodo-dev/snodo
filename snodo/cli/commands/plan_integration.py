"""Keep a plan's integration tree level with the base branch between waves.

A plan's integration branch is cut when the plan starts, so work merged to the
base branch afterwards (a hand merge, another plan) is missing from the tree
later waves build on. These helpers establish the integration branch from the
launch base, bring the base branch in before each wave and record the new base
commit in the plan's ``status.json``.
"""

import contextlib
import json
import logging
import os
from pathlib import Path

_logger = logging.getLogger(__name__)


class PlanIntegrationError(RuntimeError):
    """A plan integration branch that cannot be established or resumed."""


def sync_plan_integration(project_root: str, integration_path: Path, integration_branch: str) -> str:
    """Merge the current base branch into the plan integration worktree.

    A pinned base that is a full commit sha never moves, so there is nothing to
    merge and the integration head is returned as-is. Returns the integration
    head after the merge. A conflicting merge is aborted and reported, leaving
    the integration tree as it was.
    """
    from snodo.tools.git import is_commit_sha, open_repo, resolve_base_branch

    base_ref = resolve_base_branch(project_root)
    with open_repo(str(integration_path)) as repo:
        if is_commit_sha(base_ref):
            return repo.commit("HEAD").hexsha
        try:
            repo.git.merge("--no-edit", base_ref)
        except Exception as exc:
            with contextlib.suppress(Exception):
                repo.git.merge("--abort")
            raise RuntimeError(
                f"Cannot update plan integration branch '{integration_branch}' from '{base_ref}': "
                f"merge conflict; resolve the conflict and retry ({exc})"
            ) from exc
        return repo.commit("HEAD").hexsha


def _update_integration_record(data: dict, integration_branch: str, base_sha: str) -> None:
    """Update only the branch and head sha, keeping every other recorded key."""
    integration = data.get("integration")
    if not isinstance(integration, dict):
        integration = {}
    integration["branch"] = integration_branch
    integration["base_sha"] = base_sha
    data["integration"] = integration


def _recorded_base_from_status(plan_dir) -> str | None:
    try:
        data = json.loads((Path(plan_dir) / "status.json").read_text())
    except (OSError, ValueError):
        return None
    integration = data.get("integration") if isinstance(data, dict) else None
    if not isinstance(integration, dict):
        return None
    value = integration.get("base_branch")
    return str(value) if value else None


def refresh_plan_integration(project_root: str, plan: str, plan_dir, integration_branch) -> None:
    """Sync the integration worktree from the base branch and record its new head."""
    if not integration_branch:
        return
    from snodo.infrastructure.state import atomic_update_json
    from snodo.infrastructure.worktree import _name_component, worktree_dir
    from snodo.tools.git import BASE_BRANCH_ENV

    previous_pin = os.environ.get(BASE_BRANCH_ENV)
    recorded_base = _recorded_base_from_status(plan_dir) if not previous_pin else None
    if recorded_base:
        os.environ[BASE_BRANCH_ENV] = recorded_base
    try:
        integration_path = worktree_dir(project_root) / _name_component(plan) / "integration"
        base_sha = sync_plan_integration(project_root, integration_path, integration_branch)
    finally:
        if recorded_base:
            if previous_pin is None:
                os.environ.pop(BASE_BRANCH_ENV, None)
            else:
                os.environ[BASE_BRANCH_ENV] = previous_pin
    atomic_update_json(plan_dir, "status.json", lambda data: _update_integration_record(
        data, integration_branch, base_sha
    ), strict=True)


def restore_plan_base(previous: str | None) -> None:
    """Restore the base pin that was in the environment before the plan run."""
    from snodo.tools.git import BASE_BRANCH_ENV

    if previous is None:
        os.environ.pop(BASE_BRANCH_ENV, None)
    else:
        os.environ[BASE_BRANCH_ENV] = previous


def prepare_plan_integration(
    project_root: str,
    plan: str,
    plan_dir,
    integration: dict,
    allow_unavailable: bool = False,
) -> tuple[str | None, str | None]:
    """Establish or resume a plan's integration branch.

    Returns ``(integration_branch, previous_base_pin)``; the caller restores
    the pin with :func:`restore_plan_base` when the run ends. A resumed record
    that holds a recorded base reuses it when the environment has no pin and
    refuses a conflicting environment pin. A record without the key resumes as
    before. A freshly created record records the base next to the branch and
    starting sha.
    """
    from snodo.infrastructure.state import atomic_update_json
    from snodo.infrastructure.worktree import _name_component, worktree_dir
    from snodo.tools.git import BASE_BRANCH_ENV, open_repo, resolve_base_branch

    integration = integration if isinstance(integration, dict) else {}
    integration_branch = integration.get("branch")
    previous_pin = os.environ.get(BASE_BRANCH_ENV)
    pinned = os.environ.get(BASE_BRANCH_ENV, "")
    if integration_branch:
        recorded_base = integration.get("base_branch")
        if recorded_base:
            recorded_base = str(recorded_base)
            if pinned and pinned != recorded_base:
                raise PlanIntegrationError(
                    f"Plan '{plan}' integration base is already recorded as "
                    f"{recorded_base!r}; refusing to switch to pinned base "
                    f"{pinned!r}, because a plan cannot change base on resume."
                )
            if not pinned:
                os.environ[BASE_BRANCH_ENV] = recorded_base
        return integration_branch, previous_pin

    try:
        base_ref = resolve_base_branch(str(project_root))
        with open_repo(str(project_root)) as repo:
            base_sha = repo.commit(base_ref).hexsha
            integration_branch = f"plan/{_name_component(plan)}/integration"
            integration_path = worktree_dir(str(project_root)) / _name_component(plan) / "integration"
            integration_path.parent.mkdir(parents=True, exist_ok=True)
            if integration_branch not in repo.heads:
                repo.git.worktree("add", str(integration_path), "-b", integration_branch, base_ref)
            elif not integration_path.exists():
                repo.git.worktree("add", str(integration_path), integration_branch)
        atomic_update_json(plan_dir, "status.json", lambda data: data.update(
            integration={
                "branch": integration_branch,
                "base_sha": base_sha,
                "base_branch": base_ref,
            }
        ), strict=True)
        if not pinned:
            os.environ[BASE_BRANCH_ENV] = base_ref
    except Exception as e:
        # Validation/mock and explicitly non-isolated runs are used without a
        # Git checkout; they do not dispatch isolated task branches that could
        # land on the producer checkout.
        if allow_unavailable:
            _logger.info("Plan integration worktree unavailable for non-isolated run: %s", e)
            integration_branch = None
        else:
            raise PlanIntegrationError(
                f"Cannot establish the integration branch for plan '{plan}': {e}. "
                "Run this command from a writable Git checkout and repair the "
                "repository/worktree, then retry."
            ) from e
    if not integration_branch and not allow_unavailable:
        raise PlanIntegrationError(
            f"Plan '{plan}' has no integration branch. Repair its integration "
            "state before dispatching tasks."
        )
    return integration_branch, previous_pin
