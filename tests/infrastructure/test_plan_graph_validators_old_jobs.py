"""Validator facts for plans whose jobs fall outside the old 500-folder window."""

import json
import os
from pathlib import Path

from snodo.infrastructure.plan_graph_validators import MAX_JOBS, validators_for_task

PLAN = "old-plan"
TASK = "1.1_ticket"


def write_job(root: Path, name: str, meta: dict, *, usage=None, timestamp: int) -> Path:
    directory = root / ".snodo" / "jobs" / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "task.json").write_text(json.dumps(meta), encoding="utf-8")
    if usage is not None:
        (directory / "state.json").write_text(
            json.dumps({"usage": usage}), encoding="utf-8"
        )
    os.utime(directory, (timestamp, timestamp))
    return directory


def add_newer_filler_jobs(root: Path, count: int) -> None:
    for index in range(count):
        write_job(root, f"filler-{index:04d}", {"task_id": "other", "task_plan": "other"},
                  timestamp=index + 2)


def matching_ticket_job(root: Path) -> None:
    write_job(
        root,
        "target-job",
        {"task_id": TASK, "task_plan": PLAN},
        usage=[{
            "role": "validator:security",
            "model": "recorded-model",
            "served_model": "served-model",
            "timestamp": 1,
        }],
        timestamp=1,
    )


def test_job_at_600th_newest_is_included_in_plan_graph(tmp_path):
    add_newer_filler_jobs(tmp_path, 599)
    matching_ticket_job(tmp_path)

    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)

    assert MAX_JOBS == 5000
    assert job_id == "target-job"
    assert validators == [{
        "id": "security",
        "category": None,
        "model": "served-model",
        "decided_by": None,
        "probability": None,
        "outcome": None,
    }]


def test_plan_inside_old_window_keeps_same_result(tmp_path):
    add_newer_filler_jobs(tmp_path, 499)
    matching_ticket_job(tmp_path)

    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)

    assert job_id == "target-job"
    assert validators == [{
        "id": "security",
        "category": None,
        "model": "served-model",
        "decided_by": None,
        "probability": None,
        "outcome": None,
    }]
