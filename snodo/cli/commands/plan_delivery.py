"""Delivery helpers for plan integration branches."""

import shlex
import sys

from snodo.infrastructure.plan_delivery_judgement import completed_wave_delivery_message

from snodo.cli.commands.plan_retry import _plan_spec_path
from snodo.cli.commands.run_merge import (
    _deliver_plan_integration,
    _print_failed_check_details,
)
from snodo.core.interfaces import Task
from snodo.infrastructure.worktree import _base_ref, _name_component, worktree_dir
from snodo.tools.git import is_commit_sha, open_repo


def _remote_branch_matches(repo, remote: str, branch: str, local_sha: str) -> bool:
    """Whether the remote integration ref already names this exact commit."""
    return any(
        len(fields := line.split()) == 2
        and fields[0] == local_sha
        and fields[1] == f"refs/heads/{branch}"
        for line in repo.git.ls_remote(remote, branch).splitlines()
    )


def deliver_healthy_plan_wave(project_root, integration_branch, plan_name,
                              plan_data, protocol, mode, audit_log) -> bool:
    """Deliver the current integration head; return whether delivery failed."""
    delivery_mode = protocol.delivery_for(mode)
    base_ref = None
    commit_base = False
    try:
        with open_repo(project_root) as repo:
            try:
                base_ref = _base_ref(project_root, None)
            except Exception:
                base_ref = "HEAD"
            commit_base = is_commit_sha(base_ref)
            if integration_branch not in repo.heads:
                already_delivered = delivery_mode == "local_merge"
            elif delivery_mode == "local_merge":
                if commit_base:
                    already_delivered = True
                else:
                    ancestry = repo.git.merge_base(
                        "--is-ancestor", integration_branch, base_ref,
                        with_exceptions=False, with_extended_output=True,
                    )
                    if isinstance(ancestry, tuple):
                        already_delivered = ancestry[0] == 0
                    else:
                        already_delivered = ancestry == 0
            elif delivery_mode in {"push_branch", "change_request"}:
                local_sha = repo.commit(integration_branch).hexsha
                remote = getattr(protocol.execution, "delivery_remote", "origin")
                # A matching remote ref proves a push, not that a review request
                # exists. Providers expose creation but no portable lookup API.
                already_delivered = (
                    delivery_mode == "push_branch"
                    and _remote_branch_matches(repo, remote, integration_branch, local_sha)
                )
            else:
                already_delivered = False
    except Exception:
        already_delivered = False
    if already_delivered:
        if delivery_mode == "local_merge" and commit_base:
            print(
                f"Plan integration for wave is already delivered ({integration_branch}); "
                f"base {base_ref} is a commit, so the work stays there and needs a manual merge."
            )
        else:
            print(f"Plan integration for wave is already delivered ({integration_branch}); nothing to merge.")
        return False
    result = _deliver_plan_integration(
        str(project_root), integration_branch, str(plan_data.get("name", plan_name)),
        str(plan_data.get("intent", "")), protocol, mode, audit_log,
        integration_path=worktree_dir(str(project_root)) / _name_component(plan_name) / "integration",
        keep_branch=True,
    )
    return bool(result)


def completed_wave_work_pending(project_root, plan_data, tasks_status, integration_branch):
    """Return whether any completed wave's work is still missing from the base."""
    from snodo.infrastructure.plan_delivery_judgement import judge_completed_plan_waves

    completed_waves = [
        str(wave.get("id")) for wave in plan_data.get("waves", [])
        if wave.get("tasks") and all(
            (entry.get("status") if isinstance(entry, dict) else entry) == "completed"
            for task_id in wave.get("tasks", [])
            for entry in [tasks_status.get(task_id)]
        )
    ]
    if not completed_waves:
        return False
    _delivered, undelivered, undetermined = judge_completed_plan_waves(
        str(project_root), plan_data, completed_waves, integration_branch,
    )
    return bool(undelivered or undetermined)


def print_blocked_plan_outcome(project_root, plan_name, plan_data, statuses,
                               integration_branch):
    """Print actionable blocked-plan guidance using current Git delivery state."""
    blocked = sorted(
        task_id for task_id, entry in statuses.items()
        if (entry.get("status") if isinstance(entry, dict) else entry) == "blocked"
    )
    if not blocked:
        return
    completed_waves = [
        str(wave.get("id")) for wave in plan_data.get("waves", [])
        if wave.get("tasks") and all(
            (entry.get("status") if isinstance(entry, dict) else entry) == "completed"
            for task_id in wave.get("tasks", [])
            for entry in [statuses.get(task_id)]
        )
    ]
    delivery_message = completed_wave_delivery_message(
        project_root, plan_data, completed_waves, integration_branch,
    )
    example_task = blocked[0]
    spec_path = _plan_spec_path(project_root, plan_name, example_task)
    print(
        f"Plan unfinished: blocked task(s) {', '.join(blocked)}. "
        f"Completed waves {delivery_message}. Fix the blocked task forward "
        "within this plan: replace the task spec through "
        f"snodo plan add-task {shlex.quote(plan_name)} {shlex.quote(example_task)} "
        f"--spec-file {shlex.quote(str(spec_path))} --replace "
        "or, over MCP, generate_spec with replace=true, then run that wave. "
        "Changing the spec file by hand is not used and gives no new tries."
    )


def verify_queue_merge_head(project_root, working_directory, task_ref, protocol, audit_log, branch):
    """Verify one exact plan/queue integration commit before queue delivery."""
    from git import Repo
    from snodo.cli.commands.run_merge import _matching_task_verifications, _quality_validator_ids
    from snodo.validators.context import ValidatorContext
    from snodo.validators.quality import QualityValidator

    with Repo(project_root) as repo:
        target_commit = repo.commit(branch).hexsha
    quality = next(
        (validator for validator in getattr(protocol, "validators", [])
         if validator.validator_type == "quality"),
        None,
    )
    task = Task(id=task_ref, spec=task_ref)
    if quality is None:
        print(
            f"✓ Merged {branch} ungated: task {task_ref} at commit "
            f"{target_commit[:7]} (no quality validator declared).",
            file=sys.stderr,
        )
        return True
    validator = QualityValidator(quality, working_directory=str(working_directory))
    context = ValidatorContext(
        task=task, protocol=protocol, audit_log=audit_log,
        working_directory=str(working_directory), task_id=task_ref,
    )
    check_command = None
    try:
        check_command = validator._resolve_test_command(context)
    except Exception:
        check_command = None
    check_result = validator.evaluate(context)
    history = audit_log.get_history("verification_executed") if audit_log else []
    passing = [event for event in _matching_task_verifications(
        history, task_ref, target_commit, _quality_validator_ids(protocol),
    ) if event.data.get("outcome") in {"pass", "no_tests"}]
    if passing:
        return True
    reason = (
        f"No passing verification_executed event recorded for task {task_ref} "
        f"at commit {target_commit[:7]}."
    )
    print(f"✗ Refused queue merge for {branch}: {reason}", file=sys.stderr)
    if audit_log:
        audit_log.append_event("unverified_merge_blocked", {
            "op": "unverified_merge_blocked", "task_ref": task_ref,
            "branch": branch, "target_commit": target_commit,
            "reason": reason, "session_id": None,
        })
    _print_failed_check_details(
        check_result, command=check_command, audit_log=audit_log,
        task_ref=task_ref,
    )
    return False


def filter_plan_waves(waves: list, wave_filter):
    """Filter waves by ID. Returns None on error."""
    if wave_filter is None:
        return waves
    filtered = [w for w in waves if str(w.get("id")) == str(wave_filter)]
    if not filtered:
        print(f"Error: Wave {wave_filter} not found in plan", file=sys.stderr)
        return None
    return filtered
