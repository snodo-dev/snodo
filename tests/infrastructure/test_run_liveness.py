"""The cloud liveness snapshot reports only work that is really running.

A task record's stale ``status: running`` and an alive process number are not
enough: an ended or vanished job settles the task, and a bare process number
without a recorded process start time is trusted only for a recent start.
"""

import json
import os
import time
from pathlib import Path

import pytest

from snodo.infrastructure import cloud_liveness

_DAY = 24 * 60 * 60.0


def _write(path: Path, data: dict, *, age: float = 0.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    if age:
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))


def _task_row(now: float, **extra) -> dict:
    row = {
        "id": "t_1",
        "status": "running",
        "started_at": now,
        "_pid": 123,
        "_process_identity": (None, None),
        "_last_activity": now,
        "_job_id": None,
    }
    row.update(extra)
    return row


@pytest.mark.parametrize("job_status", ["completed", "failed", "unmerged", None])
def test_running_task_whose_job_ended_or_is_gone_is_not_live(monkeypatch, job_status):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "_pid_alive", lambda _pid: True)
    row = _task_row(now, _job_id="j_1")
    jobs = {}
    if job_status is not None:
        jobs["j_1"] = {
            "id": "j_1", "status": job_status, "started_at": now,
            "_pid": 123, "_process_identity": (None, None),
            "_last_activity": now, "_job_id": None,
        }
    assert cloud_liveness._run_is_stale(row, now, jobs) is True


def test_old_record_with_reused_bare_pid_is_not_live(monkeypatch):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "_pid_alive", lambda _pid: True)
    row = _task_row(
        now,
        started_at=now - 30 * _DAY,
        _last_activity=now - 30 * _DAY,
    )
    assert cloud_liveness._run_is_stale(row, now) is True


def test_recent_record_without_process_start_time_stays_live(monkeypatch):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "_pid_alive", lambda _pid: True)
    row = _task_row(
        now,
        started_at=now - 3600,
        _last_activity=now - 30 * _DAY,
    )
    assert cloud_liveness._run_is_stale(row, now) is False


def test_record_with_process_start_time_is_still_judged_by_identity(monkeypatch):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "process_identity_matches", lambda *a: True)
    row = _task_row(
        now,
        started_at=now - 30 * _DAY,
        _process_identity=(now - 30 * _DAY, "host"),
        _last_activity=now - 30 * _DAY,
    )
    assert cloud_liveness._run_is_stale(row, now) is False


def test_five_hour_task_with_running_job_stays_live(monkeypatch):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "_pid_alive", lambda _pid: True)
    row = _task_row(
        now,
        started_at=now - 5 * 3600,
        _pid=None,
        _last_activity=now - 5 * 3600,
        _job_id="j_live",
    )
    jobs = {
        "j_live": {
            "id": "j_live", "status": "running",
            "started_at": now - 5 * 3600,
            "_pid": 456, "_process_identity": (None, None),
            "_last_activity": now - 5 * 3600, "_job_id": None,
        },
    }
    assert cloud_liveness._run_is_stale(row, now, jobs) is False


def test_snapshot_contains_only_the_task_that_really_runs(tmp_path):
    root = tmp_path / "project"
    now = time.time()
    old = 30 * _DAY
    five_hours = 5 * 3600

    # Running task records whose jobs have settled or vanished.
    for task_id, job_id, job_status in (
        ("t_completed", "j_completed", "completed"),
        ("t_failed", "j_failed", "failed"),
        ("t_unmerged", "j_unmerged", "unmerged"),
    ):
        _write(
            root / ".snodo" / "tasks" / task_id / "state.json",
            {"status": "running", "started_at": now - old,
             "pid": os.getpid(), "job_id": job_id},
            age=old,
        )
        _write(
            root / ".snodo" / "jobs" / job_id / "state.json",
            {"status": job_status, "started_at": now - old,
             "pid": os.getpid()},
            age=old,
        )
    _write(
        root / ".snodo" / "tasks" / "t_gone" / "state.json",
        {"status": "running", "started_at": now - old,
         "pid": os.getpid(), "job_id": "j_gone"},
        age=old,
    )

    # Old bare-pid record: its number now belongs to this live test process.
    _write(
        root / ".snodo" / "tasks" / "t_reused_pid" / "state.json",
        {"status": "running", "started_at": now - old, "pid": os.getpid()},
        age=old,
    )

    # A five-hour task whose own process is not alive, kept live by its job.
    _write(
        root / ".snodo" / "tasks" / "t_live" / "state.json",
        {"status": "running", "started_at": now - five_hours,
         "pid": 999_999_999, "job_id": "j_live"},
        age=five_hours,
    )
    _write(
        root / ".snodo" / "jobs" / "j_live" / "state.json",
        {"status": "running", "started_at": now - five_hours,
         "pid": os.getpid()},
        age=five_hours,
    )

    snapshot = cloud_liveness.build_liveness_snapshot("sess_test", str(root))

    assert snapshot is not None
    assert [task["id"] for task in snapshot["tasks"]] == ["t_live"]
    assert snapshot["tasks"][0]["status"] == "running"
