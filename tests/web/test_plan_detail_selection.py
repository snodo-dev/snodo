"""Validator selector enrichment in the plan detail."""

import json

from snodo.infrastructure import plan_detail, plan_selection


def make_plan(tmp_path):
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text(
        "name: example\nwaves:\n  - id: 1\n    tasks: [a, b]\n"
    )


def test_detail_includes_validator_selection(tmp_path):
    make_plan(tmp_path)
    job = tmp_path / ".snodo" / "jobs" / "one"
    job.mkdir(parents=True)
    (job / "task.json").write_text(json.dumps({"task_id": "a", "task_plan": "example"}))
    (job / "stdout.log").write_text("    security: model selected qwen4 (decided_by=jev, p=0.85)\n")

    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert detail["validator_selection"] == {
        "a": {"security": {"model": "qwen4", "decided_by": "jev", "probability": 0.85}}
    }


def test_detail_without_logs_has_empty_selection(tmp_path):
    make_plan(tmp_path)
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert detail["validator_selection"] == {}


def test_selection_reader_failure_is_isolated(tmp_path, monkeypatch):
    make_plan(tmp_path)
    original = plan_detail.build_plan_detail(tmp_path, "example")

    def fail(project, name, task_ids):
        assert project == tmp_path
        assert name == "example"
        assert task_ids == ["a", "b"]
        raise OSError("unavailable")

    monkeypatch.setattr(plan_selection, "validator_selection", fail)
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert detail["validator_selection"] == {}
    assert detail == original
