"""Running task enrichment in the plan detail."""

import json

import pytest

from snodo.web import plan_detail_view, plan_now


def make_project(tmp_path, statuses):
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text("name: example\nwaves:\n  - id: 1\n    tasks: [a, b]\n")
    (plan / "status.json").write_text(json.dumps({"tasks": statuses}))
    return plan


def test_running_task_details_in_payload(tmp_path):
    plan = make_project(tmp_path, {"a": "in_progress", "b": "done"})
    wave = plan / "wave_1"
    wave.mkdir()
    (wave / "a_task.md").write_text("Files that may change: `src/app.py`, `tests/test_app.py`\n")
    jobs = tmp_path / ".snodo" / "jobs"
    parent = jobs / "j_aaa"
    parent.mkdir(parents=True)
    (parent / "stdout.log").write_text("coder model: example/model (source: jev)\n")
    job = jobs / "j_bbb"
    job.mkdir()
    (job / "task.json").write_text(json.dumps({
        "task_plan": "example", "task_id": "a", "model": "example/model", "parent_job": "j_aaa",
    }))
    (job / "stdout.log").write_text("working\nfinished step\n")
    detail = plan_detail_view.build_plan_detail(tmp_path, "example")
    assert detail["now"] == {"a": {
        "job_id": "j_bbb", "model": "example/model", "source": "jev",
        "files": ["src/app.py", "tests/test_app.py"], "last_line": "finished step",
    }}
    assert plan_now.running_now(tmp_path, "example", detail["tasks"]) == detail["now"]


def test_no_running_tasks(tmp_path):
    make_project(tmp_path, {"a": "done", "b": "pending"})
    assert plan_detail_view.build_plan_detail(tmp_path, "example")["now"] == {}


def test_running_without_job(tmp_path):
    make_project(tmp_path, {"a": "running"})
    assert plan_detail_view.build_plan_detail(tmp_path, "example")["now"] == {"a": {
        "job_id": "", "model": "", "source": "", "files": [], "last_line": "",
    }}


@pytest.mark.parametrize("helper", ["task_job", "coder_source", "owned_files"])
def test_helper_failure_is_isolated(tmp_path, monkeypatch, helper):
    make_project(tmp_path, {"a": "running"})

    def fail(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(plan_now, helper, fail)
    detail = plan_detail_view.build_plan_detail(tmp_path, "example")
    assert detail["now"] == {}
    assert detail["tasks"]["a"]["status"] == "running"
    assert len(detail["waves"]) == 1
