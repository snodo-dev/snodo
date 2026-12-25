"""Tests for task_ref on liveness task nodes and job rows."""

import json
from pathlib import Path
from unittest.mock import patch

from snodo.infrastructure import cloud_liveness
from snodo.infrastructure.liveness_join import wire_for_lease

STARTED = 1787000000.0


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _plan(root: Path, name: str, task_ids: list[str], statuses: dict) -> None:
    plan = root / ".snodo" / "plans" / name
    _write(plan / "status.json", {"tasks": statuses})
    members = ", ".join(f"'{task_id}'" for task_id in task_ids)
    (plan / "plan.yml").write_text(f"waves:\n  - id: 1\n    tasks: [{members}]\n")


def _job(root: Path, job_id: str, task_id: str, status: str = "running") -> None:
    job = root / ".snodo" / "jobs" / job_id
    _write(job / "state.json", {"status": status, "started_at": STARTED})
    _write(job / "task.json", {"task_id": task_id})


def _task(root: Path, task_id: str, status: str = "running") -> None:
    _write(root / ".snodo" / "tasks" / task_id / "state.json", {
        "status": status, "started_at": STARTED,
    })


def _snapshot(root: Path) -> dict:
    with patch.object(
        cloud_liveness, "resolve_home", lambda: root.parent / "nohome",
    ):
        return cloud_liveness.build_liveness_snapshot("sess_refs", str(root))


def test_fresh_start_job_nests_under_original_task_with_task_ref(tmp_path):
    root = tmp_path / "project"
    _plan(root, "demo", ["1.1_alpha", "1.2_beta"], {
        "1.1_alpha": "in_progress", "1.2_beta": "pending",
    })
    job_id = "j_abcdef123456"
    _job(root, job_id, "1.1_alpha_fresh_j_abcdef123456")

    body = _snapshot(root)

    plan = body["plans"][0]
    nodes = {task["id"]: task for task in plan["waves"][0]["tasks"]}
    assert set(nodes) == {"1.1_alpha", "1.2_beta"}
    assert all(task["task_ref"] == task["id"] for task in nodes.values())
    assert [job["id"] for job in nodes["1.1_alpha"]["jobs"]] == [job_id]
    assert nodes["1.1_alpha"]["jobs"][0]["task_ref"] == "1.1_alpha"
    assert body["jobs"] == []


def test_recovery_task_row_and_job_point_at_original_task(tmp_path):
    root = tmp_path / "project"
    _task(root, "2.1_gamma_fix_1")
    _job(root, "j_fix", "2.1_gamma_fix_1")

    body = _snapshot(root)

    task_row = next(row for row in body["tasks"] if row["id"] == "2.1_gamma_fix_1")
    assert task_row["task_ref"] == "2.1_gamma"
    job = next(row for row in body["jobs"] if row["id"] == "j_fix")
    assert job["task_ref"] == "2.1_gamma"


def test_legitimate_plan_task_ids_ending_in_fresh_or_fix_are_untouched(tmp_path):
    root = tmp_path / "project"
    _plan(root, "live", ["3.1_fix_1", "3.2_fresh_0123456789ab"], {
        "3.1_fix_1": "in_progress", "3.2_fresh_0123456789ab": "pending",
    })
    _job(root, "j_fix_ok", "3.1_fix_1")
    _job(root, "j_fresh_ok", "3.2_fresh_0123456789ab")
    _plan(root, "done", ["4.1_fix_2"], {"4.1_fix_2": "completed"})
    _task(root, "4.1_fix_2")
    _job(root, "j_done_fix", "4.1_fix_2")

    body = _snapshot(root)

    live = next(plan for plan in body["plans"] if plan["name"] == "live")
    nodes = {task["id"]: task for task in live["waves"][0]["tasks"]}
    assert nodes["3.1_fix_1"]["task_ref"] == "3.1_fix_1"
    assert nodes["3.2_fresh_0123456789ab"]["task_ref"] == "3.2_fresh_0123456789ab"
    assert nodes["3.1_fix_1"]["jobs"][0]["task_ref"] == "3.1_fix_1"
    assert nodes["3.2_fresh_0123456789ab"]["jobs"][0]["task_ref"] == (
        "3.2_fresh_0123456789ab"
    )
    top_task = next(row for row in body["tasks"] if row["id"] == "4.1_fix_2")
    assert top_task["task_ref"] == "4.1_fix_2"
    top_job = next(row for row in body["jobs"] if row["id"] == "j_done_fix")
    assert top_job["task_ref"] == "4.1_fix_2"


def test_below_gate_strips_new_task_ref_keys_and_keeps_top_level_job_ref(tmp_path):
    root = tmp_path / "project"
    _plan(root, "demo", ["1.1_alpha"], {"1.1_alpha": "in_progress"})
    _job(root, "j_nested", "1.1_alpha_fresh_j_abcdef123456")
    _job(root, "j_top", "t_top_fresh_j_abcdef123456")
    _task(root, "2.2_delta_fix_1")

    body = _snapshot(root)

    task = body["plans"][0]["waves"][0]["tasks"][0]
    assert task["task_ref"] == "1.1_alpha"
    assert task["jobs"][0]["task_ref"] == "1.1_alpha"
    top_task = next(row for row in body["tasks"] if row["id"] == "2.2_delta_fix_1")
    assert top_task["task_ref"] == "2.2_delta"
    top_job = next(row for row in body["jobs"] if row["id"] == "j_top")
    assert top_job["task_ref"] == "t_top"

    older = wire_for_lease(body, 11)

    for plan in older["plans"]:
        assert "plan_name" not in plan
        for wave in plan.get("waves", []):
            for node in wave.get("tasks", []):
                assert "task_ref" not in node
                assert all("task_ref" not in job for job in node.get("jobs", []))
        for node in plan.get("tasks", []):
            assert "task_ref" not in node
            assert all("task_ref" not in job for job in node.get("jobs", []))
    assert all("task_ref" not in row for row in older["tasks"])
    old_top_job = next(row for row in older["jobs"] if row["id"] == "j_top")
    assert old_top_job["task_ref"] == "t_top"
