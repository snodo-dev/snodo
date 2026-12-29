"""Task branch merge operations on successful task completion.

FILE: snodo/cli/commands/run_merge.py
"""

import logging
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

from snodo.compiler.models import Protocol
from snodo.core.interfaces import Task
from snodo.tools.git import is_commit_sha, open_repo

_logger = logging.getLogger(__name__)

_MERGE_COMMIT_LIMIT = 50
_CHANGE_REQUEST_TITLE_LIMIT = 200
_CHANGE_REQUEST_BODY_LIMIT = 10_000


def _change_request_content(repo: Any, branch: str, task: Any) -> tuple[str, str]:
    """Build bounded, provider-neutral change-request title and body."""
    subject = ""
    try:
        commit_message = repo.commit(branch).message or ""
        subject = commit_message.splitlines()[0].strip() if commit_message.splitlines() else ""
    except Exception as e:
        _logger.debug("Could not read task branch commit subject: %s", e)
    if not subject:
        subject = next((line.strip() for line in task.spec.splitlines() if line.strip()), "Task")
    title = " ".join(subject.split())[:_CHANGE_REQUEST_TITLE_LIMIT]
    body = f"Task id: {task.id}\n\n{task.spec}"[:_CHANGE_REQUEST_BODY_LIMIT]
    return title, body


def _merge_target_sha(project_root: str, target_ref: Optional[str]) -> str:
    """Return the current tip of the ref that this merge will update."""
    try:
        with open_repo(str(Path(project_root))) as repo:
            return repo.commit(target_ref).hexsha if target_ref else repo.head.commit.hexsha
    except Exception as e:
        _logger.debug("Could not resolve merge target %s before merge: %s", target_ref or "HEAD", e)
        return ""


def _merge_delivery(project_root: str, base_sha: str, merge_sha: str) -> dict:
    """Measure the work Snodo merged, or return no metrics on any read failure."""
    if not base_sha or not merge_sha:
        return {}
    try:
        with open_repo(str(Path(project_root))) as repo:
            commits = list(repo.iter_commits(f"{base_sha}..{merge_sha}"))
            numstat = repo.git.diff("--numstat", base_sha, merge_sha)
            files_changed = insertions = deletions = 0
            for line in numstat.splitlines():
                fields = line.split("\t", 2)
                if len(fields) != 3:
                    raise ValueError(f"Unexpected git numstat line: {line!r}")
                files_changed += 1
                if fields[0] != "-":
                    insertions += int(fields[0])
                if fields[1] != "-":
                    deletions += int(fields[1])

            result = {
                "base_sha": base_sha,
                "commit_count": len(commits),
                "commits": [
                    {"sha": commit.hexsha, "subject": commit.message.splitlines()[0] if commit.message else ""}
                    for commit in commits[:_MERGE_COMMIT_LIMIT]
                ],
                "files_changed": files_changed,
                "insertions": insertions,
                "deletions": deletions,
            }
            if len(commits) > _MERGE_COMMIT_LIMIT:
                result["commits_truncated"] = True
            return result
    except Exception as e:
        _logger.debug("Could not measure delivered merge %s..%s: %s", base_sha, merge_sha, e)
        return {}


def _plan_task_fields(project_root: str, plan_name: Optional[str], task_id: str, task: Any = None) -> dict:
    """Return local history ownership fields for a task in a plan."""
    if not plan_name:
        return {}
    wave_id = getattr(task, "plan_wave", None)
    if wave_id is None:
        try:
            import yaml
            plan_file = Path(project_root) / ".snodo" / "plans" / plan_name / "plan.yml"
            plan_data = yaml.safe_load(plan_file.read_text()) or {}
            wave_id = next(
                (wave.get("id") for wave in plan_data.get("waves", [])
                 if task_id in wave.get("tasks", [])),
                None,
            )
        except (OSError, ValueError, TypeError):
            wave_id = None
    if wave_id is None:
        return {}
    return {"plan_name": plan_name, "plan_wave": str(wave_id)}


def _verified_commit_matches_merge_target(stored_commit: str, target_commit: str) -> bool:
    """Whether a verification event's stored commit evidences the merge target.

    Real payloads carry a full SHA, so exact equality is the intended match. A
    stored value that merely abbreviates the target (a prefix of it) is also
    accepted. The reverse direction is deliberately NOT accepted: a stored
    value that has the target as its own prefix could denote a different,
    longer commit, so it must not satisfy the gate (Refs #206).
    """
    if not stored_commit or not target_commit:
        return False
    return stored_commit == target_commit or target_commit.startswith(stored_commit)


_CHECK_OUTPUT_RE = re.compile(r"\bOutput:\s*(.*)$", re.DOTALL)
_CHECK_TIMEOUT_RE = re.compile(r"timed out after ([0-9]+(?:\.[0-9]+)?)s", re.IGNORECASE)
_CHECK_EXIT_RE = re.compile(r"\(exit (\d+)\)|exit code[:\s]+(\d+)", re.IGNORECASE)
_CHECK_COMMAND_RES = (
    re.compile(r"Test command (?:not found|is not executable|timed out after [0-9.]+s): '([^']+)'"),
    re.compile(r"\bCommand: '([^']+)'"),
)


def _check_result_passed(result: Any) -> bool:
    """Whether a combined-work validator result counts as a passing check."""
    return result is None or getattr(result, "severity", None) == "pass"


def _check_command_from_result(justification: str, command: Optional[str]) -> str:
    if command:
        return command
    for pattern in _CHECK_COMMAND_RES:
        match = pattern.search(justification)
        if match:
            return match.group(1)
    return ""


def _audit_event_command(audit_log: Any, task_ref: Optional[str]) -> str:
    """Return the command recorded by the latest matching verification event."""
    if audit_log is None or not hasattr(audit_log, "get_history"):
        return ""
    try:
        history = audit_log.get_history("verification_executed")
    except Exception:
        return ""
    for event in reversed(history):
        data = getattr(event, "data", {}) or {}
        if task_ref and data.get("task_ref") != task_ref:
            continue
        command = data.get("command")
        if command:
            return str(command)
    return ""


def _print_failed_check_details(
    result: Any,
    command: Optional[str] = None,
    audit_log: Any = None,
    task_ref: Optional[str] = None,
) -> None:
    """Print what a failed combined-work check ran, how it ended, and its output tail.

    Only the evidence the validator already kept in its justification is
    printed; this adds no state, event, or verdict of its own.
    """
    if _check_result_passed(result):
        return
    justification = str(getattr(result, "justification", "") or "").strip()
    output_match = _CHECK_OUTPUT_RE.search(justification)
    if output_match:
        reason = justification[:output_match.start()].strip()
        output_tail = output_match.group(1).strip()
    else:
        reason = justification
        output_tail = ""
    lowered_reason = reason.lower()
    timeout_match = _CHECK_TIMEOUT_RE.search(reason)
    command_not_found = (
        "command not found" in lowered_reason
        or ("not found" in lowered_reason and "command" in lowered_reason)
    )
    not_executable = "not executable" in lowered_reason
    infrastructure = "infrastructure fault" in lowered_reason
    no_verdict = bool(getattr(result, "error", False)) or any((
        timeout_match, command_not_found, not_executable, infrastructure,
    ))
    resolved_command = _check_command_from_result(justification, command)
    if not resolved_command:
        resolved_command = _audit_event_command(audit_log, task_ref)
    exit_match = _CHECK_EXIT_RE.search(reason)
    exit_code = None
    if exit_match:
        exit_code = exit_match.group(1) or exit_match.group(2)
    if no_verdict:
        print(
            "  Combined-work check did not reach a verdict; this is not a test failure.",
            file=sys.stderr,
        )
    else:
        print("  Combined-work check failed.", file=sys.stderr)
    if resolved_command:
        print(f"  Command: {resolved_command}", file=sys.stderr)
    if no_verdict:
        if timeout_match:
            seconds = timeout_match.group(1)
            print(
                f"  Outcome: time limit reached (command timed out after {seconds}s).",
                file=sys.stderr,
            )
        elif command_not_found:
            print(
                f"  Outcome: command not found (exit code {exit_code or '127'}).",
                file=sys.stderr,
            )
        elif not_executable:
            print(
                f"  Outcome: command not executable (exit code {exit_code or '126'}).",
                file=sys.stderr,
            )
        elif infrastructure:
            outcome = f"exit code {exit_code}" if exit_code else "no test verdict"
            print(f"  Outcome: infrastructure fault ({outcome}).", file=sys.stderr)
        elif exit_code:
            print(f"  Outcome: exit code {exit_code}.", file=sys.stderr)
    elif exit_code:
        print(f"  Outcome: command exited with exit code {exit_code}.", file=sys.stderr)
    if reason:
        print(f"  Reason: {reason}", file=sys.stderr)
    if output_tail:
        print("  Output (last lines kept by the check):", file=sys.stderr)
        print(output_tail, file=sys.stderr)


def _quality_validator_ids(protocol: Optional[Protocol]) -> set[str]:
    """Return IDs declared for quality-type validators in the active protocol."""
    if protocol is None:
        return {"quality"}
    return {
        getattr(validator, "validator_id", "quality")
        for validator in getattr(protocol, "validators", [])
        if validator.validator_type == "quality"
    }


def _matching_task_verifications(
    history: list, task_id: str, target_commit: str,
    quality_validator_ids: Optional[set[str]] = None,
) -> list:
    """Return quality-validator records for this task and merge target."""
    from snodo.engine.recovery_lineage import belongs_to_recovery_lineage

    return [
        event for event in history
        if belongs_to_recovery_lineage(event.data.get("task_ref"), task_id)
        and event.data.get("validator_id") in (
            {"quality"} if quality_validator_ids is None else quality_validator_ids
        )
        and event.data.get("returncode") == 0
        and target_commit
        and _verified_commit_matches_merge_target(event.data.get("commit"), target_commit)
    ]


def _plan_task_ids(project_root: str, plan_name: str) -> set[str]:
    """Return task IDs declared by a plan, for integration-head evidence lookup."""
    try:
        import yaml

        path = Path(project_root) / ".snodo" / "plans" / plan_name / "plan.yml"
        plan = yaml.safe_load(path.read_text()) or {}
        return {
            str(task_id)
            for wave in plan.get("waves", [])
            for task_id in wave.get("tasks", [])
        }
    except (OSError, ValueError, TypeError, AttributeError):
        return set()


def _commit_plan_record(project_root: str, plan_name: str) -> None:
    """Commit this plan's record directory onto the branch that received the work.

    The target is the pinned base branch, not whatever the operator happens to
    have checked out. A commit base has no branch to receive the record, so do
    not commit it onto an unrelated checkout.
    """
    from git import Repo
    from snodo.infrastructure.worktree import _validate_ref, merge_lock
    from snodo.tools.git import resolve_base_branch

    record_path = Path(".snodo") / "plans" / plan_name
    try:
        base_ref = _validate_ref(resolve_base_branch(str(project_root)), "base ref")
        if is_commit_sha(base_ref):
            return
        with merge_lock(project_root):
            with Repo(project_root) as repo:
                if not (Path(project_root) / record_path).is_dir():
                    return
                try:
                    active_branch = repo.active_branch.name
                except Exception:
                    active_branch = None
                with tempfile.NamedTemporaryFile(prefix="snodo-plan-index-") as index:
                    env = {**os.environ, "GIT_INDEX_FILE": index.name}
                    repo.git.read_tree(base_ref, env=env)
                    repo.git.add("--", record_path.as_posix(), env=env)
                    tree = repo.git.write_tree(env=env)
                    head = repo.commit(base_ref).hexsha
                    if tree == repo.git.rev_parse(f"{head}^{{tree}}"):
                        return
                    commit = repo.git.commit_tree(
                        tree, "-p", head, m="chore: record plan " + plan_name,
                        env=env,
                    ).strip()
                    repo.git.update_ref(f"refs/heads/{base_ref}", commit, head)
                    try:
                        from snodo.infrastructure.branch_move_journal import record_move
                        record_move(project_root, base_ref, commit)
                    except Exception as journal_exc:
                        _logger.debug("Could not record plan-record branch move: %s", journal_exc)
                    if active_branch == base_ref:
                        repo.git.reset("-q", "HEAD", "--", record_path.as_posix())
    except Exception as exc:
        print(
            f"Could not commit records for plan {plan_name}: {exc}",
            file=sys.stderr,
        )


def _merge_on_success(
    project_root: str,
    task: Any,
    result: int,
    session_id: Optional[str],
    audit_log: Any,
    plan_name: Optional[str] = None,
    delivery: str = "local_merge",
    remote: str = "origin",
    protocol_metadata: Optional[dict] = None,
    branch_override: Optional[str] = None,
    change_request_content: Optional[tuple[str, str]] = None,
    protocol: Optional[Protocol] = None,
    verification_task_ids: Optional[set[str]] = None,
    plan_delivery_name: Optional[str] = None,
) -> tuple:
    """Merge the completed task's branch into the base branch.

    Returns (result, preserve_worktree, merged_branch). On a clean merge the
    branch is queued for deletion (after the worktree is removed) and the
    worktree is left for the caller's normal teardown. On a conflict the task
    is escalated: the branch and worktree survive for a human to resolve.
    """
    from snodo.infrastructure.worktree import (
        merge_task_branch,
        merge_lock,
        stale_index_lock,
    )
    from snodo.tools.git import GitError

    spec_for_branch = getattr(task, "root_spec", None) or task.spec
    from snodo.infrastructure.worktree import _task_identity
    _, branch = _task_identity(project_root, task.id, spec_for_branch, plan_name)
    branch = branch_override or getattr(task, "branch", None) or branch

    target_commit = ""
    try:
        with open_repo(str(Path(project_root))) as repo:
            target_commit = repo.commit(branch).hexsha
    except Exception as e:
        _logger.debug("Could not resolve commit for branch %s: %s", branch, e)

    if delivery in {"push_branch", "change_request", "local_merge"}:
        quality_validator_ids = _quality_validator_ids(protocol)
        if not quality_validator_ids:
            print(
                f"✓ Merged {branch} ungated: task {task.id} at commit "
                f"{target_commit[:7] if target_commit else 'unknown'} "
                "(no quality validator declared).",
                file=sys.stderr,
            )
        else:
            history = audit_log.get_history("verification_executed") if audit_log else []
            if verification_task_ids is not None:
                matching = [
                    event for event in history
                    if event.data.get("task_ref") in verification_task_ids
                    and event.data.get("validator_id") in quality_validator_ids
                    and event.data.get("returncode") == 0
                    and target_commit
                    and _verified_commit_matches_merge_target(
                        event.data.get("commit"), target_commit,
                    )
                ]
            else:
                matching = _matching_task_verifications(
                    history, task.id, target_commit, quality_validator_ids,
                )
            passing = [e for e in matching if e.data.get("outcome") in {"pass", "no_tests"}]
            if not passing:
                commit_display = target_commit[:7] if target_commit else "unknown"
                reason = f"No passing verification_executed event recorded for task {task.id} at commit {commit_display}."
                action = "merge" if delivery == "local_merge" else "delivery"
                print(f"✗ Refused {action} for {branch}: {reason}", file=sys.stderr)
                if audit_log:
                    audit_log.append_event("unverified_merge_blocked", {
                        "op": "unverified_merge_blocked", "task_ref": task.id,
                        "branch": branch, "target_commit": target_commit,
                        "reason": reason, "session_id": session_id,
                    })
                return 1, True, None
            accepted = passing[-1]
            commit_display = target_commit[:7] if target_commit else "unknown"
            verb = "merge" if delivery == "local_merge" else "delivery"
            if accepted.data.get("outcome") == "pass":
                print(
                    f"✓ Verified {verb} for {branch}: task {task.id} verified at commit "
                    f"{commit_display} ({accepted.data.get('command', '')}).",
                    file=sys.stderr,
                )
            else:
                print(
                    f"✓ Merged {branch} ungated: task {task.id} at commit {commit_display} "
                    "ran no tests (no test_command configured).",
                    file=sys.stderr,
                )

    if delivery in {"push_branch", "change_request"}:
        try:
            with merge_lock(project_root):
                from git import Repo
                with Repo(project_root) as repo:
                    current_commit = repo.commit(branch).hexsha
                    if current_commit != target_commit:
                        return _refuse_moved_branch(
                            branch, task, target_commit, session_id, audit_log,
                            action="delivery",
                        )
                    repo.git.push(remote, f"{target_commit}:refs/heads/{branch}")
            print(f"✓ Pushed {branch} to {remote}")
            if delivery == "change_request":
                from snodo.infrastructure.worktree import _base_ref
                target_branch = _base_ref(project_root, None)
                if is_commit_sha(target_branch):
                    print(
                        f"Skipped change request for {branch}: base {target_branch} is a "
                        f"commit with no target branch, so the work stays on {branch} for a manual merge."
                    )
                    return result, False, branch
                from snodo.providers.registry import detect_provider
                provider = detect_provider(project_root, protocol_metadata)
                from snodo.providers.local import LocalProvider
                if isinstance(provider, LocalProvider):
                    raise RuntimeError("no code-host provider is configured; install/configure a provider plugin and its credentials")
                with open_repo(str(Path(project_root))) as repo:
                    title, body = change_request_content or _change_request_content(repo, branch, task)
                reference = provider.create_change_request(
                    branch, title, body,
                    target_branch=target_branch,
                )
                return result, False, (branch, reference)
            return result, False, branch
        except Exception as e:
            print(f"✗ Delivery failed for {branch}: {e}", file=sys.stderr)
            print("  The branch and worktree were left intact for manual resolution.", file=sys.stderr)
            if audit_log:
                reason = (
                    f"Change-request delivery failed: {e}. Check the configured code-host "
                    "plugin and credentials."
                    if delivery == "change_request"
                    else f"Push to {remote} failed: {e}"
                )
                audit_log.append_event("task_unmerged", {
                    "op": "task_unmerged", "task_ref": task.id, "branch": branch,
                    "reason": reason, "session_id": session_id,
                    **_plan_task_fields(project_root, plan_name, task.id, task),
                })
            return 1, True, None

    with merge_lock(project_root):
        target_ref = os.environ.get("SNODO_PLAN_INTEGRATION_BRANCH") if plan_name else None
        if plan_name and not target_ref:
            message = (
                f"Plan task {task.id} has no integration branch target; refusing to merge into "
                "the checked-out branch. Retry through `snodo plan run` after repairing plan integration state."
            )
            print(f"✗ {message}", file=sys.stderr)
            if audit_log:
                audit_log.append_event("merge_failed_escalated", {
                    "op": "merge_failed_escalated", "task_ref": task.id,
                    "branch": branch, "error": message, "session_id": session_id,
                })
            return 1, True, None
        try:
            from snodo.infrastructure.worktree import _base_ref
            effective_target = _base_ref(project_root, target_ref)
            commit_target = is_commit_sha(effective_target)
            base_sha = _merge_target_sha(project_root, effective_target)
            from git import Repo
            with Repo(project_root) as repo:
                current_commit = repo.commit(branch).hexsha
            if current_commit != target_commit:
                return _refuse_moved_branch(
                    branch, task, target_commit, session_id, audit_log,
                    action="merge",
                )
            if commit_target:
                print(
                    f"Base {effective_target} is a commit with no branch to merge into; "
                    f"the work stays on {branch} and needs a manual merge."
                )
                return result, True, branch
            res = merge_task_branch(project_root, target_commit, target_ref=target_ref)
            if isinstance(res, tuple):
                outcome, conflicting_paths = res
            else:
                outcome, conflicting_paths = res, []
        except GitError as e:
            print(f"✗ Merge failed for {branch}: {e}", file=sys.stderr)
            if stale_index_lock(project_root, e):
                print("  Stale Git index lock: no process is holding .git/index.lock. Clear it with: rm .git/index.lock", file=sys.stderr)
            print("  The branch and worktree were left intact for manual resolution.", file=sys.stderr)
            if audit_log:
                audit_log.append_event("merge_failed_escalated", {
                    "op": "merge_failed_escalated",
                    "task_ref": task.id,
                    "branch": branch,
                    "error": str(e),
                    "session_id": session_id,
                })
            return 1, True, None
        if outcome == "merged":
            merge_sha = _merge_target_sha(project_root, target_ref)
            if base_sha and merge_sha == base_sha:
                # Git reports an already-contained branch as a successful
                # merge. It did not create a delivery, so don't report it as
                # another merge (or record another task_merged event).
                return result, False, branch
            if audit_log:
                authoritative_spec = getattr(task, "root_spec", None) or getattr(task, "spec", "")
                plan_fields = (
                    {"plan_name": plan_delivery_name}
                    if plan_delivery_name
                    else _plan_task_fields(project_root, plan_name, task.id, task)
                )
                audit_log.append_event("task_merged", {
                    "op": "task_merged",
                    "task_ref": task.id,
                    "branch": branch,
                    "merge_sha": merge_sha,
                    "session_id": session_id,
                    "spec": authoritative_spec,
                    **_merge_delivery(project_root, base_sha, merge_sha),
                    **plan_fields,
                })
            print(f"✓ Merged {branch} into {target_ref or 'the base branch'}")
            return result, False, branch

        paths_str = ", ".join(conflicting_paths) if conflicting_paths else "unknown path(s)"
        print(f"✗ Merge conflict merging {branch} into the base branch.", file=sys.stderr)
        print(f"  Conflicting path(s): {paths_str}", file=sys.stderr)
        print("  The merge was rolled back (base branch left clean; source branch intact).", file=sys.stderr)
        print(f"  To perform the merge manually and resolve conflicts, run:\n    git merge {branch}", file=sys.stderr)
        if audit_log:
            audit_log.append_event("merge_conflict_escalated", {
                "op": "merge_conflict_escalated",
                "task_ref": task.id,
                "branch": branch,
                "conflicting_paths": conflicting_paths,
                "session_id": session_id,
            })
        return 1, True, None


def _refuse_moved_branch(
    branch: str, task: Any, verified_commit: str,
    session_id: Optional[str], audit_log: Any, action: str,
) -> tuple:
    """Refuse delivery when the branch no longer identifies its verified commit."""
    commit_display = verified_commit[:7] if verified_commit else "unknown"
    reason = f"Branch {branch} moved after verification from {commit_display}."
    print(f"✗ Refused {action} for {branch}: {reason}", file=sys.stderr)
    if audit_log:
        audit_log.append_event("unverified_merge_blocked", {
            "op": "unverified_merge_blocked", "task_ref": task.id,
            "branch": branch, "target_commit": verified_commit,
            "reason": reason, "session_id": session_id,
        })
    return 1, True, None


def _deliver_on_success(
    project_root: str, task: Any, result: int, session_id: Optional[str],
    audit_log: Any, protocol: Protocol, mode: str, halt_payload: Any,
    model: str, plan_name: Optional[str] = None, merge_operation: Any = None,
) -> tuple:
    """Deliver resolved work and persist the resulting task outcome."""
    deliver = merge_operation or _merge_on_success
    merge_result, preserve, branch = deliver(
        project_root, task, result, session_id, audit_log,
        plan_name=plan_name, delivery=("local_merge" if plan_name else protocol.delivery_for(mode)),
        remote=getattr(protocol.execution, "delivery_remote", "origin"),
        protocol_metadata=protocol.metadata,
        protocol=protocol,
    )
    if merge_result:
        return 2, preserve, branch
    return merge_result, preserve, branch


def _try_merge_unmerged_task(
    project_root: str,
    task_id: str,
    spec: str,
    protocol: Optional[Protocol] = None,
    session_id: Optional[str] = None,
    audit_log: Optional[Any] = None,
    plan_name: Optional[str] = None,
    mode: Optional[str] = None,
) -> Optional[bool]:
    """Attempt fast-path merge of an unmerged task branch.

    Returns:
        True: Branch existed, passed merge gate, and was merged successfully.
        False: Branch existed and passed gate, but merge failed (e.g. lock or conflict).
        None: Branch does not exist or does not pass merge gate (cannot fast-path merge).
    """
    from snodo.infrastructure.worktree import teardown_task_worktree
    from snodo.infrastructure.worktree import _task_identity
    _, branch = _task_identity(project_root, task_id, spec, plan_name)
    try:
        with open_repo(str(Path(project_root))) as repo:
            if branch not in repo.heads:
                return None
            target_commit = repo.commit(branch).hexsha
    except Exception as e:
        _logger.debug("Could not resolve branch %s for fast-path merge: %s", branch, e)
        return None

    if audit_log is None:
        from snodo.infrastructure.audit import AuditLog
        audit_log_path = Path(project_root) / ".snodo" / "audit.log"
        if audit_log_path.exists():
            audit_log = AuditLog(str(audit_log_path))

    if not audit_log and _quality_validator_ids(protocol):
        return None

    if _quality_validator_ids(protocol):
        history = audit_log.get_history("verification_executed")
        matching = _matching_task_verifications(
            history, task_id, target_commit, _quality_validator_ids(protocol),
        )
        matching_passes = [e for e in matching if e.data.get("outcome") == "pass"]
        matching_ungated = [e for e in matching if e.data.get("outcome") == "no_tests"]
        if not matching_passes and not matching_ungated:
            return None

    from snodo.cli.commands.task_record import _record_task_completion

    task = Task(id=task_id, spec=spec)
    delivery = "local_merge" if plan_name or protocol is None else protocol.delivery_for(
        mode or protocol.initial_mode
    )
    merge_result, preserve_worktree, merged_branch = _merge_on_success(
        project_root, task, 0, session_id, audit_log,
        plan_name=plan_name,
        delivery=delivery,
        remote=getattr(getattr(protocol, "execution", None), "delivery_remote", "origin"),
        protocol_metadata=getattr(protocol, "metadata", None),
        protocol=protocol,
    )
    if merge_result == 0 and merged_branch:
        try:
            teardown_task_worktree(project_root, task_id, plan_name)
        except Exception as e:
            _logger.debug("Could not tear down worktree after merge for %s: %s", task_id, e)
        _record_task_completion(project_root, task_id, "completed")
        return True
    _record_task_completion(project_root, task_id, "unmerged")
    return False


def _deliver_plan_integration(
    project_root: str, branch: str, plan_name: str, intent: str,
    protocol: Protocol, mode: str, audit_log: Any,
    integration_path: Optional[Path] = None,
    keep_branch: bool = False,
) -> int:
    """Deliver a completed plan branch using the task delivery machinery."""
    delivery = protocol.delivery_for(mode)
    task = Task(id=plan_name, spec=f"{plan_name}\n\n{intent}")
    check_result = None
    check_command = None
    if delivery in {"push_branch", "change_request", "local_merge"}:
        # Task validators ran against each task commit. The integration branch
        # has its own (merge) commit and combined tree, so verify that exact
        # tree before asking the ordinary delivery gate to accept it.
        from snodo.infrastructure.worktree import _name_component, worktree_dir
        from snodo.validators.context import ValidatorContext
        from snodo.validators.quality import QualityValidator

        integration_path = integration_path or (
            worktree_dir(project_root) / _name_component(plan_name) / "integration"
        )
        quality = next(
            (validator for validator in getattr(protocol, "validators", [])
             if validator.validator_type == "quality"),
            None,
        )
        if quality is not None:
            validator = QualityValidator(quality, working_directory=str(integration_path))
            context = ValidatorContext(
                task=task, protocol=protocol, audit_log=audit_log,
                working_directory=str(integration_path), task_id=plan_name,
            )
            try:
                check_command = validator._resolve_test_command(context)
            except Exception as exc:
                _logger.debug("Could not resolve combined-work check command: %s", exc)
            check_result = validator.evaluate(context)
            # Always let the delivery gate make the final decision. A failed
            # integration-head run records its verification_executed event;
            # the gate then refuses it using the ordinary
            # unverified_merge_blocked path and preserves the integration
            # branch/worktree for human resolution.
    result, preserve, _ = _merge_on_success(
        project_root, task, 0, None, audit_log,
        delivery=delivery,
        remote=getattr(protocol.execution, "delivery_remote", "origin"),
        protocol_metadata=protocol.metadata,
        protocol=protocol,
        verification_task_ids=_plan_task_ids(project_root, plan_name) | {plan_name},
        branch_override=branch,
        change_request_content=(
            f"Deliver plan: {plan_name}"[:_CHANGE_REQUEST_TITLE_LIMIT],
            f"Plan: {plan_name}\n\nIntent: {intent}"[:_CHANGE_REQUEST_BODY_LIMIT],
        ),
        plan_delivery_name=plan_name,
    )
    if result:
        _print_failed_check_details(
            check_result, command=check_command, audit_log=audit_log,
            task_ref=plan_name,
        )
        return 2
    if delivery == "local_merge":
        _commit_plan_record(project_root, plan_name)
    if delivery == "local_merge" and not preserve and not keep_branch:
        from snodo.infrastructure.worktree import _name_component, worktree_dir
        from snodo.tools.git import open_repo
        integration_path = integration_path or (
            worktree_dir(project_root) / _name_component(plan_name) / "integration"
        )
        try:
            with open_repo(project_root) as repo:
                repo.git.worktree("remove", "--force", str(integration_path))
                repo.git.branch("-D", branch)
        except Exception as exc:
            _logger.warning("Could not clean up delivered plan integration branch %s: %s", branch, exc)
    return 0
