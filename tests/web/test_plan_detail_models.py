"""Validator model enrichment in the plan detail."""

import json

from snodo.infrastructure import plan_detail, plan_models


def project_with_jobs(tmp_path):
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text(
        "name: example\nwaves:\n  - id: 1\n    tasks: [a]\n  - id: 2\n    tasks: [b]\n"
    )
    for name, task, usage in (
        ("one", "a", [{"role": "validator:review", "model": "requested",
                       "served_model": "actual", "timestamp": "2026-01-01"}]),
        ("two", "b", None),
        ("outside", "c", [{"role": "validator:review", "model": "other", "timestamp": "2026-01-01"}]),
    ):
        job = tmp_path / ".snodo" / "jobs" / name
        job.mkdir(parents=True)
        (job / "task.json").write_text(json.dumps({"task_id": task, "task_plan": "example"}))
        (job / "state.json").write_text(json.dumps({"usage": usage}))


def test_detail_includes_models_for_plan_tasks(tmp_path):
    project_with_jobs(tmp_path)
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert detail["validator_models"] == {"a": {"review": "actual"}, "b": {}}


def test_model_reader_failure_is_isolated(tmp_path, monkeypatch):
    project_with_jobs(tmp_path)

    def fail(project, name, task_ids):
        assert project == tmp_path
        assert name == "example"
        assert task_ids == ["a", "b"]
        raise OSError("unavailable")

    monkeypatch.setattr(plan_models, "validator_models", fail)
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert detail["validator_models"] == {}
    assert set(detail["tasks"]) == {"a", "b"}
    assert len(detail["waves"]) == 2
