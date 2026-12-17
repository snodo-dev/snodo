"""Post-execution backstop for a diff that mass-deletes a file's content.

FILE: snodo/validators/mass_deletion.py

Issue #944: a coder rewrote files from partial reads and committed
``+355/-7,705``, leaving ``CHANGELOG.md`` at 21 lines and ``validation.py``
at 45.  The tool-boundary write guard stops the in-process write it can see;
this check judges the committed diff against the task's base so a host CLI or
any other path that bypasses that boundary cannot deliver the same outcome.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from snodo.core.interfaces import ValidatorResult

#: Validator id recorded on the blocker.  It reuses the ordinary post-execute
#: blocker path; no new state, severity, halt type, or audit event is added.
VALIDATOR_ID = "mass_deletion"

#: Thresholds for calling one file's change a mass deletion, all in one place.
#:
#: A file must lose at least 50 lines and at least 75% of its lines at the
#: task base, and end at no more than 25% of that earlier line count.  An
#: ordinary refactor replaces lines with similar amounts of new content (the
#: resulting size stays high) or shrinks a file moderately, and stays below
#: the 50-line floor or above the 25% resulting fraction.  Deleting a file
#: (status D) and renaming it (status R) are skipped before these numbers are
#: applied.  Change these values here to tune the backstop everywhere.
MASS_DELETION_THRESHOLDS: Dict[str, float] = {
    "min_removed_lines": 50,
    "min_removed_fraction": 0.75,
    "max_resulting_fraction": 0.25,
}


@dataclass(frozen=True)
class MassDeletion:
    """One modified file whose content was mass-deleted between two refs."""

    path: str
    removed_lines: int
    original_lines: int
    resulting_lines: int


def _split_nul_fields(raw: str) -> List[str]:
    return [field for field in raw.split("\0") if field != ""]


def _name_status_records(raw: str) -> List[tuple]:
    """``(letter, path)`` for each ``--name-status -z`` record."""
    fields = _split_nul_fields(raw)
    records: List[tuple] = []
    i = 0
    while i < len(fields):
        letter = fields[i][:1] if fields[i] else "?"
        i += 1
        if letter in ("R", "C"):
            if i + 1 >= len(fields):
                break
            records.append((letter, fields[i + 1]))
            i += 2
        else:
            if i >= len(fields):
                break
            records.append((letter, fields[i]))
            i += 1
    return records


def _numstat_records(raw: str) -> List[tuple]:
    """``(added, deleted, path)`` for each ``--numstat -z`` record.

    ``None`` marks a binary file whose line count git reports as ``-``.
    """
    fields = _split_nul_fields(raw)
    records: List[tuple] = []
    i = 0
    while i < len(fields):
        try:
            raw_added, raw_deleted, path = fields[i].split("\t", 2)
        except ValueError:
            break
        i += 1
        if path == "":
            if i + 1 >= len(fields):
                break
            path = fields[i + 1]
            i += 2
        added = None if raw_added == "-" else int(raw_added)
        deleted = None if raw_deleted == "-" else int(raw_deleted)
        records.append((added, deleted, path))
    return records


def _line_count(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def _base_line_count(repo: Any, ref: str, path: str) -> Optional[int]:
    try:
        blob = repo.commit(ref).tree / path
        return _line_count(blob.data_stream.read())
    except Exception:
        return None


def find_mass_deletions(
    git_mcp: Any,
    base_ref: str,
    head_ref: str = "HEAD",
    thresholds: Optional[Dict[str, float]] = None,
) -> List[MassDeletion]:
    """Return modified files whose diff lost most of their content.

    Reads git's own ``--name-status`` and ``--numstat`` output against the
    task base, with rename detection.  Additions, deletions, and renames are
    skipped by status letter; binary files are skipped because git reports no
    line counts for them.
    """
    limits = MASS_DELETION_THRESHOLDS if thresholds is None else thresholds
    repo = git_mcp.repo
    common = ("--find-renames", base_ref, head_ref, "--")
    status_raw = repo.git.diff("--name-status", "-z", *common)
    numstat_raw = repo.git.diff("--numstat", "-z", *common)
    statuses = _name_status_records(str(status_raw))
    stats = _numstat_records(str(numstat_raw))
    findings: List[MassDeletion] = []
    for (letter, path), (added, deleted, stat_path) in zip(statuses, stats):
        if letter != "M" or added is None or deleted is None:
            continue
        if deleted < limits["min_removed_lines"]:
            continue
        old_lines = _base_line_count(repo, base_ref, stat_path or path)
        if not old_lines:
            continue
        resulting = max(old_lines - deleted + added, 0)
        if deleted / old_lines < limits["min_removed_fraction"]:
            continue
        if resulting / old_lines > limits["max_resulting_fraction"]:
            continue
        findings.append(MassDeletion(
            path=stat_path or path,
            removed_lines=deleted,
            original_lines=old_lines,
            resulting_lines=resulting,
        ))
    return findings


def mass_deletion_result(
    git_mcp: Any,
    base_ref: str,
    head_ref: str = "HEAD",
) -> Optional[ValidatorResult]:
    """A blocker naming every mass-deleted file, or None when none is found."""
    try:
        findings = find_mass_deletions(git_mcp, base_ref, head_ref)
    except Exception:
        return None
    if not findings:
        return None
    details = "; ".join(
        f"{finding.path}: removed {finding.removed_lines} lines, resulting size "
        f"{finding.resulting_lines} lines (was {finding.original_lines})"
        for finding in findings
    )
    return ValidatorResult(
        validator_id=VALIDATOR_ID,
        severity="blocker",
        justification="Mass deletion detected: " + details,
    )
