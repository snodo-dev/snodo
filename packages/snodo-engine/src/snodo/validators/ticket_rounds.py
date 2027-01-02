"""Round detection and the whole-ticket view shared by post-execute judges."""

from __future__ import annotations

import hashlib
import json
from typing import Optional

from snodo.validators.change import ChangeContext, ensure_change_context


def _is_repair_round(context: object) -> bool:
    """True when this task is a repair round in a recovery chain."""
    task = getattr(context, "task", None)
    if task is None:
        return False
    try:
        depth = int(getattr(task, "depth", 0) or 0)
    except (TypeError, ValueError):
        depth = 0
    return depth > 0 or bool(getattr(task, "prior_failures", None))


def failed_test_result(evidence: list) -> object | None:
    """The quality gate blocks review on a failure or operational error, not a warning."""
    return next((item for item in evidence if getattr(item, "error", False)
                 or getattr(item, "severity", None) == "blocker"), None)


def first_review(context: object) -> bool:
    """Infer whether every earlier attempt was skipped due to a failed quality gate.

    Failure records are the existing recovery history; absent or ambiguous history
    is treated as an earlier review to avoid sending a finding back twice.
    """
    if not _is_repair_round(context):
        return True
    task = getattr(context, "task", None)
    failures = getattr(task, "prior_failures", None) or []
    protocol = getattr(context, "protocol", None)
    get_validator = getattr(protocol, "get_validator", None)
    attempts = {}
    for failure in failures:
        if not isinstance(failure, dict) or not failure.get("attempt"):
            return False
        attempts.setdefault(failure["attempt"], []).append(failure)
    try:
        depth = int(getattr(task, "depth", 0) or 0)
    except (TypeError, ValueError):
        return False
    if not depth or set(attempts) != set(range(1, depth + 1)):
        return False
    for records in attempts.values():
        failed_quality = False
        for record in records:
            vid = record.get("validator_id", "")
            spec = get_validator(vid) if callable(get_validator) else None
            kind = getattr(spec, "validator_type", None)
            if kind == "review":
                return False
            if (kind == "quality" or (kind is None and vid == "quality")) and record.get("severity") == "blocker":
                failed_quality = True
        if not failed_quality:
            return False
    return True


def _artifact_files(artifacts: list) -> list:
    """File paths from the engine artifact list, without bookkeeping markers."""
    files = []
    for artifact in artifacts:
        if not isinstance(artifact, str):
            continue
        if artifact == "git_commit" or artifact.startswith("git_error:"):
            continue
        if artifact.startswith("code_generated_for_"):
            continue
        if artifact.strip():
            files.append(artifact)
    return sorted(set(files))


def _changed_files(git_mcp: object, ref1: str | None, ref2: str) -> list:
    if git_mcp is None or not ref1:
        return []
    try:
        paths = git_mcp.changed_paths_between_refs(ref1, ref2)
    except Exception:  # noqa: BLE001 — a failed path read is reported as absence
        return []
    if not isinstance(paths, (list, tuple, set)):
        return []
    return sorted(
        {str(path) for path in paths if isinstance(path, str) and path.strip()}
    )


def _ticket_fork_point(context: object, head: str = "HEAD") -> str | None:
    """Return the commit where the ticket's work began."""
    git_mcp = getattr(context, "git_mcp", None)
    base_ref = getattr(context, "base_ref", None)
    if git_mcp is None:
        return base_ref
    candidates = []
    try:
        from snodo.tools.git import resolve_base_branch

        project_root = getattr(git_mcp, "project_root", None)
        if project_root:
            candidates.append(resolve_base_branch(str(project_root)))
    except Exception:  # noqa: BLE001,S110 — fall back to the captured round base
        pass
    if base_ref:
        candidates.append(base_ref)

    repo = getattr(git_mcp, "repo", None)
    if repo is not None:
        for ref in candidates:
            try:
                base_commit = repo.commit(ref)
                head_commit = repo.commit(head)
                bases = repo.merge_base(base_commit, head_commit)
                sha = getattr(bases[0], "hexsha", None) if bases else None
                if isinstance(sha, str) and sha:
                    return sha
            except Exception:  # noqa: BLE001 — try the next candidate
                if ref == base_ref:
                    return base_ref
                continue
    return base_ref


def _change_for_range(git_mcp: object, fork_point: str) -> ChangeContext:
    label = f"{fork_point}..HEAD"
    try:
        diff = git_mcp.diff_between_refs(fork_point, "HEAD")
    except Exception:  # noqa: BLE001 — an unreadable range is reported, not fatal
        return ChangeContext(
            label=label,
            diff=f"(unable to read diff {label})",
            readable=False,
        )
    return ChangeContext(label=label, diff=str(diff), readable=True)


def _repair_round_view(context: object, artifacts: list) -> tuple:
    """The whole ticket's files, this round's files, and the whole change."""
    files = _artifact_files(artifacts)
    git_mcp = getattr(context, "git_mcp", None)
    base_ref = getattr(context, "base_ref", None)
    fork_point = _ticket_fork_point(context)

    ticket_files = _changed_files(git_mcp, fork_point, "HEAD") if fork_point else []
    if not ticket_files:
        ticket_files = files
    round_files = _changed_files(git_mcp, base_ref, "HEAD") if base_ref else []
    if not round_files:
        round_files = files

    if git_mcp is not None and fork_point:
        change = _change_for_range(git_mcp, fork_point)
    else:
        change = ensure_change_context(context)
    return ticket_files, round_files, change


def ticket_text(context: object) -> str:
    """Return the authoritative ticket, never a repair round's coder input."""
    task = getattr(context, "task", None)
    if task is None:
        return ""
    root_spec = getattr(task, "root_spec", None)
    if root_spec is not None:
        return str(root_spec)
    # A repair round's ``spec`` contains earlier failures.  Without the root
    # ticket there is no safe ticket text to judge in that round.
    if _is_repair_round(context):
        return ""
    return str(getattr(task, "spec", "") or "")


def review_cache_subject(context: object, tree: Optional[str]) -> Optional[str]:
    """Identify the ticket, files, test evidence and round a review judged.

    The round flag is part of the subject because the first and later rounds
    ask different questions.  In particular, a later round cannot reuse the
    first round's fault review even when its diff is unchanged.
    """
    if not tree:
        return None
    artifacts = list(getattr(context, "artifacts", None) or [])
    repair = _is_repair_round(context)
    if repair:
        ticket_files, round_files, change = _repair_round_view(context, artifacts)
    else:
        ticket_files = _artifact_files(artifacts)
        round_files = ticket_files
        change = ensure_change_context(context)
    evidence = [
        (
            str(getattr(item, "validator_id", "") or ""),
            str(getattr(item, "severity", "") or ""),
            str(getattr(item, "justification", "") or ""),
            bool(getattr(item, "error", False)),
        )
        for item in (getattr(context, "execution_evidence", None) or [])
    ]
    payload = {
        "ticket": ticket_text(context),
        "first_round": first_review(context),
        "ticket_files": ticket_files,
        "round_files": round_files,
        "change": getattr(change, "diff", "") if change is not None else "",
        "test_results": evidence,
        "tree": tree,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return "review|" + hashlib.sha256(encoded).hexdigest()


__all__ = [
    "_is_repair_round",
    "_repair_round_view",
    "review_cache_subject",
    "ticket_text",
]
