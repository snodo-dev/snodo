"""Tests for the streaming plan audit reader."""

import json
from datetime import datetime, timezone

from snodo.infrastructure.plan_audit_events import read_plan_events


def _event(second, event_type, **data):
    return {
        "timestamp": f"2025-01-01T00:00:{second:02d}+00:00",
        "event_type": event_type,
        "data": data,
    }


def _write_log(root, lines):
    directory = root / ".snodo"
    directory.mkdir()
    (directory / "audit.log").write_bytes(b"\n".join(lines) + b"\n")


def _line(event):
    return json.dumps(event).encode()


def test_plan_timeline_and_time_bounds(tmp_path):
    base = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
    _write_log(tmp_path, [
        _line(_event(1, "dispatch", task_ref="1", coder="other")),
        _line(_event(4, "validate", task_ref="1", phase="post_execute",
                     validators_invoked=["tests"], results={"tests": "pass"}, outcome="pass")),
        b"{malformed",
        b'"\xff"',
        _line(_event(2, "plan_run", plan_name="my-plan")),
        _line(_event(3, "dispatch", task_ref="1", coder="coder")),
        _line(_event(5, "task_merged", task_ref="1", branch="work", merge_sha="abc")),
        _line(_event(6, "task_merged", task_ref="my-plan", branch="plan", merge_sha="def")),
        _line(_event(7, "transition", task_ref="1")),
        _line(_event(8, "dispatch", task_ref="other")),
    ])
    events = read_plan_events(tmp_path, "my-plan", ["1"], since=base + 2, until=base + 6)
    assert [e["type"] for e in events] == ["plan_run", "dispatch", "validate", "task_merged", "task_merged"]
    assert [e["t"] for e in events] == [base + i for i in range(2, 7)]
    assert events[0] == {"t": base + 2, "type": "plan_run", "task": None,
                         "phase": None, "outcome": None, "validators": [],
                         "branch": None, "merge_sha": None, "coder": None}
    assert events[1]["coder"] == "coder"
    assert events[2]["phase"] == "post_execute"
    assert events[2]["validators"] == ["tests"]
    assert events[2]["outcome"] == "pass"
    assert (events[3]["task"], events[3]["branch"], events[3]["merge_sha"]) == ("1", "work", "abc")
    assert events[4]["task"] == "my-plan"


def test_limit_keeps_newest_even_when_log_is_out_of_order(tmp_path):
    _write_log(tmp_path, [_line(_event(i, "dispatch", task_ref="1")) for i in (5, 1, 4, 3, 2)])
    events = read_plan_events(tmp_path, "plan", ["1"], limit=2)
    assert [datetime.fromtimestamp(e["t"], timezone.utc).second for e in events] == [4, 5]
    assert read_plan_events(tmp_path, "plan", ["1"], limit=0) == []


def test_missing_log(tmp_path):
    assert read_plan_events(tmp_path, "plan", ["1"]) == []
