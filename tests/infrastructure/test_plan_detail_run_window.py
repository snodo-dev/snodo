"""Run-window tests for plans with cut-off earlier attempts."""

import json
from pathlib import Path

import yaml

from snodo.infrastructure.plan_detail import build_plan_detail

PLAN_NAME = "run-window"


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _write_plan(root: Path, statuses: dict[str, dict]) -> None:
    plan_dir = root / ".snodo" / "plans" / PLAN_NAME
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "plan.yml").write_text(
        yaml.safe_dump(
            {
                "name": PLAN_NAME,
                "intent": "Check the run window.",
                "waves": [
                    {
                        "id": 1,
                        "depends_on": [],
                        "tasks": list(statuses),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _write_json(plan_dir / "status.json", {"tasks": statuses})


def _write_run(root: Path, task_id: str, attempt: str, record: dict) -> None:
    path = root / ".snodo" / "tasks" / task_id / "attempts" / f"{attempt}.json"
    _write_json(path, record)


def test_cut_off_first_run_followed_by_ended_run_gives_end(tmp_path):
    root = tmp_path / "project"
    task_id = "1.1_work"
    _write_plan(root, {task_id: {"status": "halted"}})
    _write_run(
        root,
        task_id,
        "1",
        {"started_at": 10, "status": "running"},
    )
    _write_run(
        root,
        task_id,
        "2",
        {
            "started_at": 20,
            "completed_at": 25,
            "status": "halted",
            "halt": {"status": "blocked"},
        },
    )

    detail = build_plan_detail(root, PLAN_NAME)

    assert detail["run_window"]["end"] == 25
    runs = detail["tasks"][task_id]["runs"]
    assert runs[0]["started_at"] == 10
    assert runs[0]["status"] == "running"
    assert runs[0]["completed_at"] is None


def test_latest_run_without_end_gives_null_end(tmp_path):
    root = tmp_path / "project"
    task_id = "1.1_work"
    _write_plan(root, {task_id: {"status": "running"}})
    _write_run(
        root,
        task_id,
        "1",
        {"started_at": 10, "completed_at": 15, "status": "completed"},
    )
    _write_run(
        root,
        task_id,
        "2",
        {"started_at": 20, "status": "running"},
    )

    detail = build_plan_detail(root, PLAN_NAME)

    assert detail["run_window"]["end"] is None


def test_task_in_progress_in_status_gives_null_end(tmp_path):
    root = tmp_path / "project"
    task_id = "1.1_work"
    _write_plan(root, {task_id: {"status": "in_progress"}})
    _write_run(
        root,
        task_id,
        "1",
        {"started_at": 10, "completed_at": 15, "status": "completed"},
    )

    detail = build_plan_detail(root, PLAN_NAME)

    assert detail["run_window"]["end"] is None


def test_two_tasks_with_one_really_running_give_null_end(tmp_path):
    root = tmp_path / "project"
    done_task = "1.1_done"
    running_task = "1.2_running"
    _write_plan(
        root,
        {
            done_task: {"status": "completed"},
            running_task: {"status": "running"},
        },
    )
    _write_run(
        root,
        done_task,
        "1",
        {"started_at": 10, "completed_at": 15, "status": "completed"},
    )
    _write_run(
        root,
        running_task,
        "1",
        {"started_at": 20, "status": "running"},
    )

    detail = build_plan_detail(root, PLAN_NAME)

    assert detail["run_window"]["end"] is None
