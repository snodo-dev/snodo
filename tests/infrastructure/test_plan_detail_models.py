"""Validator model labels filled from usage, tests-only and validate events."""

from __future__ import annotations

import json

import yaml

from snodo.infrastructure import plan_detail, plan_graph_delivery


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _project(tmp_path, tasks):
    plan_dir = tmp_path / ".snodo" / "plans" / "example"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        yaml.safe_dump({
            "name": "example",
            "intent": "Build it",
            "waves": [{"id": 1, "tasks": tasks}],
        }),
        encoding="utf-8",
    )
    _write_json(
        plan_dir / "status.json",
        {"tasks": {task: "completed" for task in tasks}},
    )
    (tmp_path / ".snodo" / "protocol.yml").write_text(
        yaml.safe_dump({
            "validators": [
                {"validator_id": "quality", "validator_type": "quality"},
                {"validator_id": "architecture", "validator_type": "architecture"},
                {"validator_id": "security", "validator_type": "security"},
                {"validator_id": "review", "validator_type": "review"},
            ],
        }),
        encoding="utf-8",
    )


def _job(tmp_path, name, task_id, usage):
    job = tmp_path / ".snodo" / "jobs" / name
    _write_json(job / "task.json", {"task_id": task_id, "task_plan": "example"})
    _write_json(job / "state.json", {"usage": usage})


def _usage(role, model):
    return {
        "role": f"validator:{role}",
        "model": model,
        "served_model": model,
        "timestamp": "2026-01-01T00:00:00+00:00",
    }


def _validate(tmp_path, task_ref, results):
    path = tmp_path / ".snodo" / "audit.log"
    event = {
        "event_type": "validate",
        "data": {
            "plan_name": "example",
            "task_ref": task_ref,
            "phase": "post_execute",
            "results": results,
        },
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event) + "\n")


def test_validator_models_use_usage_quality_label_and_event_fallback(tmp_path):
    _project(tmp_path, ["a", "b", "quiet", "empty"])
    _job(tmp_path, "job-a", "a", [
        _usage("quality", "usage-quality-model"),
        _usage("security", "openai/security-usage-model"),
    ])
    _job(tmp_path, "job-quiet", "quiet", [_usage("review", "quiet-review-model")])
    _validate(tmp_path, "a", [
        {"validator_id": "quality", "severity": "pass", "model": "event-quality-model"},
        {"validator_id": "security", "severity": "pass", "model": "event-security-model"},
    ])
    _validate(tmp_path, "b", [
        {"validator_id": "architecture", "severity": "warn", "model": "arch-model"},
    ])

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert detail["validator_models"] == {
        "a": {
            "quality": "no model (tests)",
            "security": "openai/security-usage-model",
        },
        "b": {"architecture": "arch-model"},
        "quiet": {"review": "quiet-review-model"},
    }


def test_delivery_failure_for_one_task_leaves_other_tasks_filled(tmp_path, monkeypatch):
    _project(tmp_path, ["a", "b"])
    _job(tmp_path, "job-a", "a", [
        _usage("quality", "usage-quality-model"),
        _usage("security", "usage-security-model"),
    ])
    _job(tmp_path, "job-b", "b", [])
    _validate(tmp_path, "b", [
        {"validator_id": "architecture", "severity": "pass", "model": "arch-model"},
    ])
    real = plan_graph_delivery.delivery_for_task

    def failing_for_a(project_root, plan_name, task_ref):
        if task_ref == "a":
            raise OSError("audit log unavailable")
        return real(project_root, plan_name, task_ref)

    monkeypatch.setattr(plan_graph_delivery, "delivery_for_task", failing_for_a)

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert detail["validator_models"]["a"] == {
        "quality": "usage-quality-model",
        "security": "usage-security-model",
    }
    assert detail["validator_models"]["b"] == {"architecture": "arch-model"}


def test_existing_entry_without_validate_events_or_usage_is_kept(tmp_path):
    _project(tmp_path, ["t"])
    models = {"t": {"security": "openai/existing-model"}}

    filled = plan_detail._fill_validator_models(
        tmp_path, "example", ["t"], models, {"security": "security"}
    )

    assert filled == {"t": {"security": "openai/existing-model"}}
