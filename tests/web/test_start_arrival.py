"""Tests for the read-only first-task arrival reader."""

from __future__ import annotations

import json
import os

from snodo.web.start_arrival import read_arrival

NAMES = [
    "Checks before coding",
    "Writing the code",
    "Tests and acceptance",
    "Merging into main",
]


def _jobs(project):
    return project / ".snodo" / "jobs"


def _job(project, job_id, words="Add the greeting to the page", *, state=None, inflight=None,
         timestamp=None, task_extra=None, broken_state=False):
    job = _jobs(project) / job_id
    job.mkdir(parents=True, exist_ok=True)
    task = {"description": words, "task_id": "task_demo"}
    if task_extra:
        task.update(task_extra)
    (job / "task.json").write_text(json.dumps(task), encoding="utf-8")
    if broken_state:
        (job / "state.json").write_text("{half written", encoding="utf-8")
    elif state is not None:
        (job / "state.json").write_text(json.dumps(state), encoding="utf-8")
    if inflight is not None:
        (job / "inflight.json").write_text(json.dumps(inflight), encoding="utf-8")
    if timestamp is not None:
        os.utime(job, (timestamp, timestamp))
    return job


def _states(arrival):
    return [stage["state"] for stage in arrival["stages"]]


def _inflight_call(role):
    return {"call_1": {"role": role, "model": "test-model", "task_ref": "task_demo", "started_at": 1.0}}


def _names(arrival):
    return [stage["name"] for stage in arrival["stages"]]


def test_no_job_returns_none(tmp_path):
    assert read_arrival(tmp_path) is None

    project = tmp_path / "project"
    (project / ".snodo" / "jobs").mkdir(parents=True)
    assert read_arrival(project) is None

    # A plan-run folder and a folder without task words are not a task.
    plan = _jobs(project) / "j_plan"
    plan.mkdir()
    (plan / "task.json").write_text(json.dumps({"plan_name": "demo"}), encoding="utf-8")
    empty = _jobs(project) / "j_empty"
    empty.mkdir()
    (empty / "task.json").write_text(json.dumps({"task_id": "task_x"}), encoding="utf-8")
    assert read_arrival(project) is None


def test_checks_going_on(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_checks",
        state={"status": "running"},
        inflight=_inflight_call("validator:security"),
    )

    arrival = read_arrival(project)

    assert arrival is not None
    assert arrival["text"] == "Add the greeting to the page"
    assert _names(arrival) == NAMES
    assert _states(arrival) == ["now", "later", "later", "later"]
    assert "security" in arrival["stages"][0]["note"]
    assert all(set(stage) == {"name", "state", "note"} for stage in arrival["stages"])


def test_the_coder_at_work(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_code",
        state={"status": "running"},
        inflight=_inflight_call("coder"),
    )

    arrival = read_arrival(project)

    assert _states(arrival) == ["done", "now", "later", "later"]
    assert arrival["stages"][0]["note"] == "checks passed"
    assert arrival["stages"][1]["note"]


def test_checks_after_the_code(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_after",
        state={
            "status": "running",
            "pre_validation": {"outcome": "passed", "validator_results": []},
        },
        inflight=_inflight_call("validator:quality"),
    )

    arrival = read_arrival(project)

    assert _states(arrival) == ["done", "done", "now", "later"]
    assert "quality" in arrival["stages"][2]["note"]


def test_merged_task_has_four_done_stages(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_done",
        state={
            "status": "completed",
            "halt": {
                "status": "completed",
                "final_decision": "completed",
                "halt_type": "completed",
                "phase": "complete",
                "pre_validation": {"outcome": "passed"},
                "post_validation": {"outcome": "passed"},
            },
        },
    )

    arrival = read_arrival(project)

    assert _states(arrival) == ["done", "done", "done", "done"]
    assert arrival["stages"][3]["note"] == "merged into main"


def test_stopped_by_a_check_before_the_code(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_pre",
        state={
            "status": "failed",
            "halt": {
                "status": "blocked",
                "final_decision": "blocker",
                "phase": "pre_execute",
                "reason": "the task asks for a forbidden file",
                "pre_validation": {
                    "outcome": "blocked",
                    "validator_results": [
                        {
                            "validator_id": "security",
                            "severity": "blocker",
                            "justification": "the task asks for a forbidden file",
                        }
                    ],
                },
            },
        },
    )

    arrival = read_arrival(project)

    assert _states(arrival) == ["failed", "later", "later", "later"]
    assert arrival["stages"][0]["note"] == "the task asks for a forbidden file"


def test_stopped_by_the_tests(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_tests",
        state={
            "status": "failed",
            "halt": {
                "status": "blocked",
                "final_decision": "blocker",
                "phase": "post_execute",
                "pre_validation": {"outcome": "passed"},
                "post_validation": {
                    "outcome": "blocked",
                    "validator_results": [
                        {
                            "validator_id": "quality",
                            "severity": "blocker",
                            "justification": "the tests failed",
                        }
                    ],
                },
            },
        },
    )

    arrival = read_arrival(project)

    assert _states(arrival) == ["done", "done", "failed", "later"]
    assert arrival["stages"][2]["note"] == "the tests failed"


def test_broken_state_file_never_raises_and_marks_nothing_done(tmp_path):
    project = tmp_path / "project"
    _job(project, "j_broken", broken_state=True)

    arrival = read_arrival(project)

    assert arrival is not None
    assert arrival["text"] == "Add the greeting to the page"
    assert _names(arrival) == NAMES
    assert _states(arrival) == ["later", "later", "later", "later"]


def test_broken_inflight_file_never_raises(tmp_path):
    project = tmp_path / "project"
    job = _job(project, "j_inflight", state={"status": "running"})
    (job / "inflight.json").write_text("{not json", encoding="utf-8")

    arrival = read_arrival(project)

    assert arrival is not None
    assert _states(arrival) == ["now", "later", "later", "later"]


def test_two_jobs_newer_one_counts(tmp_path):
    project = tmp_path / "project"
    _job(
        project,
        "j_old",
        words="the older task",
        state={"status": "completed", "halt": {"status": "completed", "phase": "complete"}},
        timestamp=100,
    )
    _job(
        project,
        "j_new",
        words="the newer task",
        state={"status": "running"},
        inflight=_inflight_call("coder"),
        timestamp=200,
    )

    arrival = read_arrival(project)

    assert arrival["text"] == "the newer task"
    assert _states(arrival) == ["done", "now", "later", "later"]


def test_planted_key_is_hidden_and_words_are_bounded(tmp_path):
    project = tmp_path / "project"
    secret = "sk-planted-secret-value-123456"
    _job(
        project,
        "j_secret",
        words=f"Use key {secret} and token=topsecretvalue {('word ' * 120)}",
        state={"status": "running"},
        inflight=_inflight_call("validator:security"),
    )

    arrival = read_arrival(project)
    rendered = json.dumps(arrival)

    assert secret not in rendered
    assert "topsecretvalue" not in rendered
    assert "[redacted]" in arrival["text"]
    assert len(arrival["text"]) <= 400


def test_malformed_task_and_missing_project_are_safe(tmp_path):
    assert read_arrival(tmp_path / "missing") is None
    assert read_arrival(None) is None

    project = tmp_path / "project"
    job = _jobs(project) / "j_bad_task"
    job.mkdir(parents=True)
    (job / "task.json").write_text("not json", encoding="utf-8")
    assert read_arrival(project) is None
