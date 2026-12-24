"""Tests for the pure job supersession rule."""

from __future__ import annotations

import copy

from snodo.job_supersession import superseded_job_ids


def row(job_id: str, status: str, created_at=None, **fields):
    value = {"id": job_id, "status": status, "created_at": created_at}
    value.update(fields)
    return value


def test_older_failed_ticket_job_is_superseded_by_same_task_and_plan():
    jobs = [
        row("j1", "failed", 1, task_ref="task-1", plan="plan-a"),
        row("j2", "completed", 2, task_ref="task-1", plan="plan-a"),
    ]
    assert superseded_job_ids(jobs) == {"j1"}


def test_newest_job_is_not_superseded():
    jobs = [
        row("j1", "failed", 1, task_ref="task-1", plan="plan-a"),
        row("j2", "failed", 2, task_ref="task-1", plan="plan-a"),
    ]
    assert superseded_job_ids(jobs) == {"j1"}


def test_different_plans_with_same_task_id_stay_independent():
    jobs = [
        row("j1", "failed", 1, task_ref="task-1", plan="plan-a"),
        row("j2", "completed", 2, task_ref="task-1", plan="plan-b"),
    ]
    assert superseded_job_ids(jobs) == set()


def test_queue_run_rows_are_grouped_by_queues_value():
    jobs = [
        row("q1", "failed", 1, job_type="queue", queues="default"),
        row("q2", "completed", 2, job_type="queue", queues="default"),
        row("q3", "failed", 3, job_type="queue", queues="build"),
    ]
    assert superseded_job_ids(jobs) == {"q1"}


def test_queues_value_without_task_ref_uses_queue_identity():
    jobs = [
        row("q1", "failed", 1, queues="default"),
        row("q2", "failed", 2, queues="default"),
        row("q3", "failed", 3, queues="other"),
    ]
    assert superseded_job_ids(jobs) == {"q1"}


def test_plan_run_rows_are_grouped_by_plan_name():
    jobs = [
        row("p1", "failed", 1, plan="release"),
        row("p2", "completed", 2, plan="release"),
        row("p3", "failed", 3, plan="other"),
    ]
    assert superseded_job_ids(jobs) == {"p1"}


def test_row_without_identity_is_never_superseded():
    jobs = [
        row("j1", "failed", 1),
        row("j2", "failed", 2),
        row("j3", "failed", 3, task_ref=""),
        row("j4", "failed", 4, plan=""),
    ]
    assert superseded_job_ids(jobs) == set()


def test_running_and_queued_rows_are_never_superseded():
    jobs = [
        row("j1", "running", 1, task_ref="task-1", plan="plan-a"),
        row("j2", "queued", 2, task_ref="task-1", plan="plan-a"),
        row("j3", "completed", 3, task_ref="task-1", plan="plan-a"),
    ]
    assert superseded_job_ids(jobs) == set()


def test_running_newest_supersedes_older_terminal_rows():
    jobs = [
        row("j1", "failed", 1, task_ref="task-1", plan="plan-a"),
        row("j2", "completed", 2, task_ref="task-1", plan="plan-a"),
        row("j3", "running", 3, task_ref="task-1", plan="plan-a"),
    ]
    assert superseded_job_ids(jobs) == {"j1", "j2"}


def test_all_terminal_statuses_are_superseded():
    jobs = [
        row("c", "completed", 1, plan="p"),
        row("f", "failed", 2, plan="p"),
        row("x", "cancelled", 3, plan="p"),
        row("u", "unmerged", 4, plan="p"),
        row("current", "completed", 5, plan="p"),
    ]
    assert superseded_job_ids(jobs) == {"c", "f", "x", "u"}


def test_created_at_ties_use_larger_job_id_as_newest():
    jobs = [
        row("job-a", "failed", 10, task_ref="task-1", plan="plan-a"),
        row("job-b", "completed", 10, task_ref="task-1", plan="plan-a"),
    ]
    assert superseded_job_ids(jobs) == {"job-a"}


def test_missing_created_at_is_treated_as_oldest():
    jobs = [
        row("old", "failed", None, task_ref="task-1", plan="plan-a"),
        row("new", "completed", 1, task_ref="task-1", plan="plan-a"),
    ]
    assert superseded_job_ids(jobs) == {"old"}


def test_input_is_not_changed():
    jobs = [
        row("j1", "failed", 1, task_ref="task-1", plan="plan-a"),
        row("j2", "completed", 2, task_ref="task-1", plan="plan-a"),
        row("q1", "failed", 1, job_type="queue", queues="default"),
        row("q2", "failed", 2, job_type="queue", queues="default"),
    ]
    before = copy.deepcopy(jobs)
    superseded_job_ids(jobs)
    assert jobs == before
