"""Tests for the read-only Now activity tree."""

from __future__ import annotations

import json
import os
from pathlib import Path

from snodo.dashboard.stop_words import BEING_SORTED_OUT, NEEDS_YOU, NOT_PICKED_UP
from snodo.web.now_tree import project_now_tree

NOW = 1_700_000_000


def _json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _plan(root: Path, name: str, tasks: dict[str, str], waves: list[list[str]], stamp: int) -> None:
    directory = root / ".snodo" / "plans" / name
    _json(directory / "status.json", {"tasks": tasks})
    lines = "intent: test\nwaves:\n" + "".join(
        f"  - id: w{i}\n    tasks: [{', '.join(wave)}]\n" for i, wave in enumerate(waves, 1)
    )
    (directory / "plan.yml").write_text(lines, encoding="utf-8")
    os.utime(directory / "status.json", (stamp, stamp))


def _job(root: Path, jid: str, tid: str, status: str, start: int | None,
         plan: str | None = None, *, created_at: int | None = None,
         queues: str | None = None, job_type: str | None = None,
         task_plan: str | None = None, halt_type: str | None = None,
         completed_at: int | None = None) -> None:
    task = {"task_id": tid}
    if plan:
        task["plan_name"] = plan
    if task_plan:
        task["task_plan"] = task_plan
    if queues is not None:
        task["queue_run"] = True
        task["queues"] = queues
    _json(root / ".snodo" / "jobs" / jid / "task.json", task)
    state = {"status": status, "started_at": start}
    if created_at is not None:
        state["created_at"] = created_at
    if completed_at is not None:
        state["completed_at"] = completed_at
    if job_type is not None:
        state["job_type"] = job_type
    if halt_type is not None:
        state["halt"] = {"halt_type": halt_type}
    _json(root / ".snodo" / "jobs" / jid / "state.json", state)


def test_recent_tree_status_counts_running_and_outside_plan(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "done", {"a": "completed", "b": "blocked"}, [["a"], ["b"]], NOW - 3600)
    _plan(root, "old", {"z": "completed"}, [["z"]], NOW - 2 * 86400)
    _job(root, "run", "c", "running", NOW - 42)
    _json(root / ".snodo" / "jobs" / "run" / "task.json", {"task_id": "c"})
    result = project_now_tree(root, NOW)
    assert result["liveness"] == "working"
    assert [plan["name"] for plan in result["plans"]] == ["done"]
    assert result["plans"][0]["waves"][1]["status_counts"] == {"blocked": 1}
    assert result["plans"][0]["waves"][1]["tasks"][0]["status"] == "blocked"
    assert result["outside_plan"][0]["elapsed_seconds"] == 42
    assert "old" not in [p["name"] for p in result["plans"]]


def test_recent_idle_and_missing_projects(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "done", {"a": "completed"}, [["a"]], NOW - 10)
    assert project_now_tree(root, NOW)["liveness"] == "reporting_not_progressing"
    assert project_now_tree(tmp_path / "missing", NOW)["liveness"] == "no_recent_signal"


def test_unreadable_project_does_not_raise(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "project"
    _plan(root, "plan", {"a": "completed"}, [["a"]], NOW - 10)
    original = Path.iterdir

    def unreadable(path: Path):
        if path == root / ".snodo" / "plans":
            raise PermissionError("denied")
        return original(path)

    monkeypatch.setattr(Path, "iterdir", unreadable)
    result = project_now_tree(root, NOW)
    assert result["liveness"] == "no_recent_signal"
    assert result["plans"] == []


def test_existing_project_with_only_old_activity_has_no_recent_signal(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "old", {"a": "completed"}, [["a"]], NOW - 2 * 86400)
    result = project_now_tree(root, NOW)
    assert result["liveness"] == "no_recent_signal"
    assert result["plans"] == []
    assert result["last_activity"] is None


def test_plans_are_ordered_by_most_recent_activity(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "older", {"a": "completed"}, [["a"]], NOW - 7200)
    _plan(root, "newer", {"b": "completed"}, [["b"]], NOW - 300)
    result = project_now_tree(root, NOW)
    assert [plan["name"] for plan in result["plans"]] == ["newer", "older"]


def _recon(root: Path, name: str, state: dict[str, object]) -> None:
    _json(root / ".snodo" / "recons" / name / "state.json", state)


def test_live_recon_is_project_working_signal(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "project"
    _recon(root, "run", {"status": "running", "created_at": NOW - 120, "pid": 123})
    monkeypatch.setattr("snodo.web.recon_runs.os.kill", lambda pid, signal: None)

    result = project_now_tree(root, NOW)

    assert result["liveness"] == "working"
    assert result["last_activity"] == NOW - 120
    assert result["plans"] == []
    assert result["outside_plan"] == []


def test_stale_recon_is_recent_signal_but_not_working(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _recon(root, "stale", {"status": "running", "created_at": NOW - 2 * 3600, "pid": 987654321})

    result = project_now_tree(root, NOW)

    assert result["liveness"] == "reporting_not_progressing"
    assert result["last_activity"] == NOW - 2 * 3600
    assert result["plans"] == []


def test_queue_label_comes_from_latest_plan_run_record(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "queued", {"a": "in_progress"}, [["a"]], NOW - 10)
    _plan(root, "ordinary", {"b": "in_progress"}, [["b"]], NOW - 20)
    audit = root / ".snodo" / "audit.log"
    audit.parent.mkdir(parents=True, exist_ok=True)
    audit.write_text(
        json.dumps({"event_type": "plan_run", "data": {
            "plan_name": "queued", "trigger": "queue", "queue": "overnight"
        }}) + "\n"
        + json.dumps({"event_type": "plan_run", "data": {
            "plan_name": "ordinary", "trigger": "cli"
        }}) + "\n",
        encoding="utf-8",
    )

    result = project_now_tree(root, NOW)
    rows = {plan["name"]: plan for plan in result["plans"]}

    assert rows["queued"]["queue_label"] == "via queue overnight"
    assert "queue_label" not in rows["ordinary"]


def test_superseded_failed_outside_job_is_flagged_and_kept(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _job(root, "old-failed", "task-1", "failed", NOW - 60, task_plan="plan-a")
    _job(root, "newer-done", "task-1", "completed", None, task_plan="plan-a",
         created_at=NOW - 2 * 86400)

    result = project_now_tree(root, NOW)

    rows = {row["job_id"]: row for row in result["outside_plan"]}
    assert rows["old-failed"]["status"] == "failed"
    assert rows["old-failed"]["superseded"] is True


def test_newest_failed_outside_job_is_not_flagged(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _job(root, "old-failed", "task-1", "failed", NOW - 120, task_plan="plan-a",
         created_at=NOW - 120)
    _job(root, "new-failed", "task-1", "failed", NOW - 30, task_plan="plan-a",
         created_at=NOW - 30)

    result = project_now_tree(root, NOW)

    rows = result["outside_plan"]
    assert len(rows) == 1
    assert rows[0]["job_id"] == "new-failed"
    assert rows[0].get("superseded", False) is False


def test_queue_run_rows_are_superseded_by_queues_value(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _job(root, "queue-old", "queue-old", "failed", NOW - 120, queues="default",
         job_type="queue", created_at=NOW - 120)
    _job(root, "queue-new", "queue-new", "completed", NOW - 30, queues="default",
         job_type="queue", created_at=NOW - 30)
    _job(root, "queue-other", "queue-other", "failed", NOW - 60, queues="build",
         job_type="queue", created_at=NOW - 60)

    result = project_now_tree(root, NOW)

    rows = {row["job_id"]: row for row in result["outside_plan"]}
    assert rows["queue-old"]["superseded"] is True
    assert rows["queue-new"].get("superseded", False) is False
    assert rows["queue-other"].get("superseded", False) is False


def test_plan_task_rows_keep_status_file_and_no_superseded_flag(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"task-1": "blocked"}, [["task-1"]], NOW - 30)
    _job(root, "plan-job", "task-1", "failed", NOW - 60, plan="build",
         created_at=NOW - 60)

    result = project_now_tree(root, NOW)

    task = result["plans"][0]["waves"][0]["tasks"][0]
    assert task["status"] == "blocked"
    assert "superseded" not in task


def test_supersession_rule_failure_leaves_rows_unflagged(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "project"
    _job(root, "old-failed", "task-1", "failed", NOW - 60, task_plan="plan-a")
    _job(root, "newer-done", "task-1", "completed", None, task_plan="plan-a",
         created_at=NOW - 2 * 86400)

    def fail(_jobs):
        raise RuntimeError("rule unavailable")

    monkeypatch.setattr("snodo.web.now_tree.superseded_job_ids", fail)
    result = project_now_tree(root, NOW)

    rows = result["outside_plan"]
    assert len(rows) == 1
    assert "superseded" not in rows[0]


def test_stopped_jobs_carry_label_and_seconds_since_stop(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _job(root, "escalated", "task-escalated", "failed", NOW - 60,
         halt_type="escalate", completed_at=NOW - 60)
    _job(root, "blocker-ten", "task-blocker-ten", "failed", NOW - 600,
         halt_type="blocker", completed_at=NOW - 600)
    _job(root, "blocker-old", "task-blocker-old", "failed", NOW - 7200,
         halt_type="blocker", completed_at=NOW - 7200)
    _job(root, "failed-plain", "task-failed-plain", "failed", NOW - 300,
         completed_at=NOW - 300)
    _job(root, "running", "task-running", "running", NOW - 30)

    result = project_now_tree(root, NOW)
    rows = {row["task_id"]: row for row in result["outside_plan"]}

    assert rows["task-escalated"]["stop_label"] == NEEDS_YOU
    assert rows["task-escalated"]["seconds_since_stop"] == 60
    assert rows["task-blocker-ten"]["stop_label"] == BEING_SORTED_OUT
    assert rows["task-blocker-ten"]["seconds_since_stop"] == 600
    assert rows["task-blocker-old"]["stop_label"] == NOT_PICKED_UP
    assert rows["task-blocker-old"]["seconds_since_stop"] == 7200
    assert rows["task-failed-plain"]["stop_label"] == BEING_SORTED_OUT
    assert rows["task-failed-plain"]["seconds_since_stop"] == 300
    assert "stop_label" not in rows["task-running"]
    assert "seconds_since_stop" not in rows["task-running"]


def test_plan_task_gets_label_and_running_again_does_not(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"blocked": "blocked", "again": "failed"},
          [["blocked"], ["again"]], NOW - 30)
    _job(root, "blocked-job", "blocked", "failed", NOW - 60, plan="build",
         created_at=NOW - 60, halt_type="escalate", completed_at=NOW - 60)
    _job(root, "old-failed", "again", "failed", NOW - 120, plan="build",
         created_at=NOW - 120, completed_at=NOW - 120)
    _job(root, "new-running", "again", "running", NOW - 10, plan="build",
         created_at=NOW - 10)

    result = project_now_tree(root, NOW)
    tasks = {
        task["task_id"]: task
        for wave in result["plans"][0]["waves"]
        for task in wave["tasks"]
    }

    assert tasks["blocked"]["status"] == "blocked"
    assert tasks["blocked"]["stop_label"] == NEEDS_YOU
    assert tasks["blocked"]["seconds_since_stop"] == 60
    assert tasks["again"]["status"] == "failed"
    assert "stop_label" not in tasks["again"]
    assert "seconds_since_stop" not in tasks["again"]


def _task_record(root: Path, tid: str, state: dict[str, object], stamp: int | None = None) -> None:
    path = root / ".snodo" / "tasks" / tid / "state.json"
    _json(path, state)
    if stamp is not None:
        os.utime(path, (stamp, stamp))


def test_blocked_task_without_job_takes_stop_time_from_its_record(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"old": "blocked", "recent": "blocked"},
          [["old"], ["recent"]], NOW - 30)
    _task_record(root, "old", {
        "task_id": "old", "plan_name": "build", "completed_at": NOW - 8 * 3600,
    })
    _task_record(root, "recent", {
        "task_id": "recent", "task_plan": "build", "completed_at": NOW - 300,
    })

    result = project_now_tree(root, NOW)

    tasks = {
        task["task_id"]: task
        for wave in result["plans"][0]["waves"]
        for task in wave["tasks"]
    }
    assert tasks["old"]["stop_label"] == NOT_PICKED_UP
    assert tasks["old"]["seconds_since_stop"] == 8 * 3600
    assert tasks["recent"]["stop_label"] == BEING_SORTED_OUT
    assert tasks["recent"]["seconds_since_stop"] == 300


def test_blocked_task_without_job_falls_back_to_record_change_time(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"ticket": "blocked"}, [["ticket"]], NOW - 30)
    _task_record(root, "ticket", {"task_id": "ticket", "plan": "build"}, NOW - 8 * 3600)

    task = project_now_tree(root, NOW)["plans"][0]["waves"][0]["tasks"][0]

    assert task["stop_label"] == NOT_PICKED_UP
    assert task["seconds_since_stop"] == 8 * 3600


def test_blocked_task_without_record_uses_plan_status_change_time(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"ticket": "blocked"}, [["ticket"]], NOW - 8 * 3600)

    task = project_now_tree(root, NOW)["plans"][0]["waves"][0]["tasks"][0]

    assert task["stop_label"] == NOT_PICKED_UP
    assert task["seconds_since_stop"] == 8 * 3600


def test_blocked_task_record_of_another_plan_does_not_lend_its_time(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"ticket": "blocked", "untagged": "blocked"},
          [["ticket"], ["untagged"]], NOW - 300)
    _task_record(root, "ticket", {
        "task_id": "ticket", "plan_name": "other", "completed_at": NOW - 8 * 3600,
    })
    _task_record(root, "untagged", {
        "task_id": "untagged", "completed_at": NOW - 8 * 3600,
    })

    result = project_now_tree(root, NOW)
    tasks = {
        task["task_id"]: task
        for wave in result["plans"][0]["waves"]
        for task in wave["tasks"]
    }

    assert tasks["ticket"]["stop_label"] == BEING_SORTED_OUT
    assert tasks["ticket"]["seconds_since_stop"] == 300
    assert tasks["untagged"]["stop_label"] == BEING_SORTED_OUT
    assert tasks["untagged"]["seconds_since_stop"] == 300


def test_blocked_task_with_no_time_source_stays_unknown(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"blocked": "blocked", "done": "completed"},
          [["blocked"], ["done"]], NOW - 30)
    _job(root, "done-job", "done", "completed", NOW - 20, plan="build",
         created_at=NOW - 20, completed_at=NOW - 20)
    status_path = root / ".snodo" / "plans" / "build" / "status.json"
    original_stat = Path.stat

    def unavailable(path: Path, *args, **kwargs):
        if path == status_path:
            raise OSError("status change time unavailable")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", unavailable)
    result = project_now_tree(root, NOW)

    task = next(
        task
        for wave in result["plans"][0]["waves"]
        for task in wave["tasks"]
        if task["task_id"] == "blocked"
    )
    assert task["stop_label"] == BEING_SORTED_OUT
    assert task["seconds_since_stop"] is None


def test_finished_plan_tasks_have_fixed_duration_and_unknown_times(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(
        root, "build",
        {"done": "completed", "stopped": "blocked", "missing_end": "completed", "not_started": "pending"},
        [["done"], ["stopped"], ["missing_end"], ["not_started"]], NOW - 30,
    )
    _task_record(root, "done", {
        "task_id": "done", "plan_name": "build",
        "started_at": NOW - 1000, "completed_at": NOW - 400,
    })
    _task_record(root, "stopped", {
        "task_id": "stopped", "task_plan": "build",
        "started_at": NOW - 900, "completed_at": NOW - 300,
    })
    _task_record(root, "missing_end", {
        "task_id": "missing_end", "plan_name": "build", "started_at": NOW - 500,
    })
    _task_record(root, "not_started", {
        "task_id": "not_started", "plan_name": "build", "completed_at": NOW - 100,
    })
    _job(root, "missing-end-job", "missing_end", "completed", NOW - 500,
         plan="build", created_at=NOW - 500)

    result = project_now_tree(root, NOW)
    tasks = {
        task["task_id"]: task
        for wave in result["plans"][0]["waves"]
        for task in wave["tasks"]
    }
    assert tasks["done"]["elapsed_seconds"] == 600
    assert tasks["stopped"]["elapsed_seconds"] == 600
    assert tasks["stopped"]["seconds_since_stop"] == 300
    assert tasks["missing_end"]["elapsed_seconds"] is None
    assert tasks["not_started"]["elapsed_seconds"] is None

    later = project_now_tree(root, NOW + 10_000)
    later_tasks = {
        task["task_id"]: task
        for wave in later["plans"][0]["waves"]
        for task in wave["tasks"]
    }
    assert later_tasks["done"]["elapsed_seconds"] == 600
    assert later_tasks["stopped"]["elapsed_seconds"] == 600
    assert later_tasks["missing_end"]["elapsed_seconds"] is None
    assert later_tasks["not_started"]["elapsed_seconds"] is None


def test_finished_outside_plan_uses_latest_job_duration(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _job(root, "old", "outside", "completed", NOW - 1000,
         created_at=NOW - 1000, completed_at=NOW - 700)
    _job(root, "new", "outside", "completed", NOW - 500,
         created_at=NOW - 500, completed_at=NOW - 100)
    _task_record(root, "outside", {"started_at": NOW - 9000})

    result = project_now_tree(root, NOW)
    assert result["outside_plan"][0]["elapsed_seconds"] == 400
    later = project_now_tree(root, NOW + 10_000)
    assert later["outside_plan"][0]["elapsed_seconds"] == 400


def test_record_of_another_plan_does_not_supply_finished_duration(tmp_path: Path) -> None:
    root = tmp_path / "project"
    _plan(root, "build", {"ticket": "completed"}, [["ticket"]], NOW - 30)
    _task_record(root, "ticket", {
        "task_id": "ticket", "plan_name": "other",
        "started_at": NOW - 9000, "completed_at": NOW - 8000,
    })
    _job(root, "current", "ticket", "completed", NOW - 500, plan="build",
         created_at=NOW - 500, completed_at=NOW - 100)

    task = project_now_tree(root, NOW)["plans"][0]["waves"][0]["tasks"][0]

    assert task["elapsed_seconds"] == 400
