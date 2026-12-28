"""Plan audit events must not leak from earlier uses of a task ID."""

import json
from datetime import datetime, timezone

from snodo.infrastructure.plan_audit_events import read_plan_events


def _event(second, event_type, **data):
    return {
        "timestamp": f"2025-01-01T00:00:{second:02d}+00:00",
        "event_type": event_type,
        "data": data,
    }


def _write_log(root, events):
    directory = root / ".snodo"
    directory.mkdir()
    (directory / "audit.log").write_text("\n".join(map(json.dumps, events)) + "\n")


def test_reused_task_id_excludes_earlier_plan_events(tmp_path):
    task = "2.1_changelog"
    _write_log(tmp_path, [
        _event(1, "dispatch", task_ref=task),
        _event(2, "validate", task_ref=task, phase="quality"),
        _event(3, "task_merged", task_ref=task, plan_name="earlier-plan"),
        _event(4, "plan_run", plan_name="viewed-plan"),
        _event(5, "dispatch", task_ref=task),
        _event(6, "validate", task_ref=task, phase="acceptance"),
    ])
    events = read_plan_events(tmp_path, "viewed-plan", [task])
    assert [event["type"] for event in events] == ["plan_run", "dispatch", "validate"]
    assert [datetime.fromtimestamp(event["t"], timezone.utc).second for event in events] == [4, 5, 6]
    assert events[-1]["phase"] == "acceptance"


def test_other_tasks_and_events_after_merge_are_kept(tmp_path):
    _write_log(tmp_path, [
        _event(8, "validate", task_ref="reused"),
        _event(1, "dispatch", task_ref="other"),
        _event(2, "task_merged", task_ref="reused"),
        _event(3, "plan_run", task_ref="reused", plan_name="viewed"),
        _event(4, "task_merged", task_ref="reused", plan_name="earlier"),
        _event(4, "dispatch", task_ref="reused"),
        _event(5, "dispatch", task_ref="reused"),
        _event(6, "validate", task_ref="other"),
        _event(7, "task_merged", task_ref="other", plan_name="viewed"),
    ])
    events = read_plan_events(tmp_path, "viewed", ["reused", "other"])
    assert [(event["type"], event["task"]) for event in events] == [
        ("dispatch", "other"),
        ("task_merged", "reused"),
        ("plan_run", "reused"),
        ("dispatch", "reused"),
        ("validate", "other"),
        ("task_merged", "other"),
        ("validate", "reused"),
    ]


def test_plan_deliveries_kept_with_and_without_plan_name(tmp_path):
    plan = "viewed-plan"
    _write_log(tmp_path, [
        _event(1, "plan_run", plan_name=plan),
        _event(2, "task_merged", task_ref=plan, branch="plan/viewed-plan/integration"),
        _event(3, "task_merged", task_ref=plan, plan_name=plan,
               branch="plan/viewed-plan/integration"),
        _event(4, "task_merged", task_ref=plan, plan_name="other-plan"),
    ])
    events = read_plan_events(tmp_path, plan, ["1.1_task"])
    assert [event["type"] for event in events] == [
        "plan_run", "task_merged", "task_merged",
    ]
    assert [event["branch"] for event in events] == [
        None, "plan/viewed-plan/integration", "plan/viewed-plan/integration",
    ]
