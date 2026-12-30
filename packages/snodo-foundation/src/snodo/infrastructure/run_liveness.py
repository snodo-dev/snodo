"""Whether a run record is live for the cloud liveness snapshot.

FILE: snodo/infrastructure/run_liveness.py

The snapshot must not report finished work as running. Two facts settle that:

- A task record that names a job is governed by that job. If the job has
  ended — or its record is gone — the task is not live, whatever the task
  record's own status or process number says. A task that really runs keeps
  its live job's status, even after hours.
- A process number without a recorded process start time can be reused by
  the operating system, so it is trusted only for a record that started
  recently, with the same 24-hour limit as the local dashboard. A record
  with a process start time is judged by its recorded process identity, as
  before. Recent file activity remains a sign of life for records whose
  process identity cannot answer.
"""

import os
from datetime import UTC, datetime
from typing import Any, Callable, Mapping, Optional

from snodo.infrastructure.process_identity import process_identity_matches

#: A record whose state says running but has had no sign of life for this
#: long is stale. Keep this in step with the local dashboard.
STALE_AFTER_SECONDS = 600.0

#: A bare process number may have been reused after a long-lived record was
#: abandoned. Same limit as the local dashboard.
BARE_PID_TRUST_SECONDS = 24 * 60 * 60.0

#: Statuses that settle a task or job record.
SETTLED_RUN_STATUSES = frozenset({
    "completed", "failed", "cancelled", "unmerged", "blocked",
})

#: Statuses that mean a task has not begun, not that it is stale.
_PENDING_TASK_STATUS = "pending"


def pid_alive(pid: Any) -> Optional[bool]:
    """Best-effort signal-0 probe, matching the dashboard's semantics."""
    if pid is None:
        return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (ValueError, OSError):
        return None
    return True


def _epoch(value: Any) -> Optional[float]:
    """Epoch seconds for an ISO string or number; None when unanswerable."""
    if isinstance(value, (int, float)):
        return float(value)
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def _started_recently(row: Mapping, now: float) -> bool:
    """Whether a record is recent enough to trust its bare process number.

    A record without a start timestamp carries no evidence that it is old,
    so it keeps the legacy bare-pid behaviour.
    """
    started = _epoch(row.get("started_at"))
    return started is None or now - started <= BARE_PID_TRUST_SECONDS


def _active_record_is_stale(
    row: Mapping,
    now: float,
    *,
    pid_alive: Callable = pid_alive,
    identity_matches: Callable = process_identity_matches,
) -> bool:
    """Whether one non-terminal task or job record lacks live evidence."""
    activity = row.get("_last_activity")
    started_at, host = row.get("_process_identity", (None, None))
    if started_at is not None:
        matches = identity_matches(row.get("_pid"), started_at, host)
        if matches is True:
            return False
        return activity is None or now - activity >= STALE_AFTER_SECONDS
    if pid_alive(row.get("_pid")) is True and _started_recently(row, now):
        return False
    return activity is None or now - activity >= STALE_AFTER_SECONDS


def run_is_stale(
    row: Mapping,
    now: float,
    jobs: Optional[Mapping[str, Mapping]] = None,
    *,
    pid_alive: Callable = pid_alive,
    identity_matches: Callable = process_identity_matches,
) -> bool:
    """Whether a task or job record is stale for the liveness snapshot.

    A settled or pending record is not stale (it is settled, not running).
    A running task that names a job is live only when that job exists and is
    itself live; a completed, failed, or vanished job settles the task. Any
    other record is judged by process identity, or by a bare process number
    only when the record started recently, with recent activity as the
    fallback sign of life.
    """
    status = str(row.get("status") or "")
    if status in SETTLED_RUN_STATUSES or status == _PENDING_TASK_STATUS:
        return False
    job_id = row.get("_job_id")
    if job_id:
        job = (jobs or {}).get(job_id)
        if job is None:
            return True
        job_status = str(job.get("status") or "")
        if job_status in SETTLED_RUN_STATUSES:
            return True
        return _active_record_is_stale(
            job, now, pid_alive=pid_alive, identity_matches=identity_matches,
        )
    return _active_record_is_stale(
        row, now, pid_alive=pid_alive, identity_matches=identity_matches,
    )
