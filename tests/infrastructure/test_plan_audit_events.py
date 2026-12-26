"""Tests for the infrastructure streaming plan audit reader."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from snodo.infrastructure.plan_audit_events import read_plan_events


SIZE_FIELDS = ("files_changed", "insertions", "deletions")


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


def _write_lines(root, name, lines, mtime=None):
    directory = root / ".snodo"
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_bytes(b"\n".join(lines) + b"\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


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


def test_reused_task_id_excludes_earlier_plan_events(tmp_path):
    task = "2.1_changelog"
    _write_log(tmp_path, [
        _line(_event(1, "dispatch", task_ref=task)),
        _line(_event(2, "validate", task_ref=task, phase="quality")),
        _line(_event(3, "task_merged", task_ref=task, plan_name="earlier-plan")),
        _line(_event(4, "plan_run", plan_name="viewed-plan")),
        _line(_event(5, "dispatch", task_ref=task)),
        _line(_event(6, "validate", task_ref=task, phase="acceptance")),
    ])
    events = read_plan_events(tmp_path, "viewed-plan", [task])
    assert [event["type"] for event in events] == ["plan_run", "dispatch", "validate"]
    assert [datetime.fromtimestamp(event["t"], timezone.utc).second for event in events] == [4, 5, 6]
    assert events[-1]["phase"] == "acceptance"


def test_other_tasks_and_events_after_merge_are_kept(tmp_path):
    _write_log(tmp_path, [
        _line(_event(8, "validate", task_ref="reused")),
        _line(_event(1, "dispatch", task_ref="other")),
        _line(_event(2, "task_merged", task_ref="reused")),
        _line(_event(3, "plan_run", task_ref="reused", plan_name="viewed")),
        _line(_event(4, "task_merged", task_ref="reused", plan_name="earlier")),
        _line(_event(4, "dispatch", task_ref="reused")),
        _line(_event(5, "dispatch", task_ref="reused")),
        _line(_event(6, "validate", task_ref="other")),
        _line(_event(7, "task_merged", task_ref="other", plan_name="viewed")),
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


def _read_events(tmp_path, records):
    directory = tmp_path / ".snodo"
    directory.mkdir()
    lines = []
    for index, (event_type, data) in enumerate(records):
        lines.append(json.dumps({
            "timestamp": f"2025-01-01T00:00:{index:02d}+00:00",
            "event_type": event_type,
            "data": data,
            "prev_hash": "previous",
            "hash": "current",
        }))
    (directory / "audit.log").write_text("\n".join(lines) + "\n")
    return read_plan_events(tmp_path, "my-plan", ["ticket"])


def test_ticket_and_plan_merges_preserve_sizes(tmp_path):
    sizes = {"files_changed": 2, "insertions": 0, "deletions": 5}
    events = _read_events(tmp_path, [
        ("task_merged", {"task_ref": "ticket", "plan_name": "my-plan", **sizes,
                         "commit_count": 3}),
        ("task_merged", {"task_ref": "my-plan", **sizes}),
    ])
    assert [event["task"] for event in events] == ["ticket", "my-plan"]
    for event in events:
        assert {key: event[key] for key in SIZE_FIELDS} == sizes
        assert "commit_count" not in event


@pytest.mark.parametrize("field", SIZE_FIELDS)
@pytest.mark.parametrize("value", [True, False, -1, "3", None, 1.5])
def test_invalid_or_missing_size_is_omitted(tmp_path, field, value):
    sizes = dict.fromkeys(SIZE_FIELDS, 1)
    if value is None:
        del sizes[field]
    else:
        sizes[field] = value
    event, = _read_events(tmp_path, [
        ("task_merged", {"task_ref": "ticket", "plan_name": "my-plan", **sizes}),
    ])
    assert field not in event
    assert all(event[key] == 1 for key in SIZE_FIELDS if key != field)


@pytest.mark.parametrize("event_type", ["dispatch", "validate"])
def test_other_events_never_include_sizes(tmp_path, event_type):
    event, = _read_events(tmp_path, [
        (event_type, {"task_ref": "ticket", "plan_name": "my-plan",
                      **dict.fromkeys(SIZE_FIELDS, 1)}),
    ])
    assert all(key not in event for key in SIZE_FIELDS)

def test_events_found_only_in_archive(tmp_path):
    _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(1, "plan_run", plan_name="archived-plan")),
        _line(_event(2, "dispatch", task_ref="1")),
    ])
    _write_lines(tmp_path, "audit.log", [
        _line(_event(3, "dispatch", task_ref="other")),
    ])
    events = read_plan_events(tmp_path, "archived-plan", ["1"])
    assert [(event["type"], event["task"]) for event in events] == [
        ("plan_run", None),
        ("dispatch", "1"),
    ]


def test_events_split_across_archive_and_active_log_are_in_time_order(tmp_path):
    _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(1, "plan_run", plan_name="my-plan")),
        _line(_event(4, "validate", task_ref="1", phase="acceptance")),
    ])
    _write_lines(tmp_path, "audit.log", [
        _line(_event(5, "task_merged", task_ref="1")),
        _line(_event(2, "dispatch", task_ref="1")),
    ])
    events = read_plan_events(tmp_path, "my-plan", ["1"])
    assert [event["type"] for event in events] == [
        "plan_run",
        "dispatch",
        "validate",
        "task_merged",
    ]
    assert [datetime.fromtimestamp(event["t"], timezone.utc).second for event in events] == [
        1, 2, 4, 5,
    ]


def test_equal_timestamps_keep_archive_before_active_log(tmp_path):
    _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(2, "dispatch", task_ref="1")),
    ])
    _write_lines(tmp_path, "audit.log", [
        _line(_event(2, "validate", task_ref="1")),
    ])
    events = read_plan_events(tmp_path, "plan", ["1"])
    assert [event["type"] for event in events] == ["dispatch", "validate"]


def test_limit_applies_across_archive_and_active_log(tmp_path):
    _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(1, "dispatch", task_ref="1")),
        _line(_event(3, "dispatch", task_ref="1")),
    ])
    _write_lines(tmp_path, "audit.log", [
        _line(_event(2, "dispatch", task_ref="1")),
        _line(_event(4, "dispatch", task_ref="1")),
        _line(_event(5, "dispatch", task_ref="1")),
    ])
    events = read_plan_events(tmp_path, "plan", ["1"], limit=3)
    assert [datetime.fromtimestamp(event["t"], timezone.utc).second for event in events] == [
        3, 4, 5,
    ]


def test_since_skips_archive_modified_before_bound(tmp_path):
    base = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
    _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(5, "dispatch", task_ref="1")),
    ], mtime=base - 1_000)
    _write_lines(tmp_path, "audit.log", [
        _line(_event(3, "dispatch", task_ref="1")),
    ])
    events = read_plan_events(tmp_path, "plan", ["1"], since=base + 2)
    assert [datetime.fromtimestamp(event["t"], timezone.utc).second for event in events] == [3]


def test_missing_active_log_still_reads_archives(tmp_path):
    _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(1, "plan_run", plan_name="my-plan")),
        _line(_event(2, "dispatch", task_ref="1")),
    ])
    events = read_plan_events(tmp_path, "my-plan", ["1"])
    assert [event["type"] for event in events] == ["plan_run", "dispatch"]


def test_unreadable_archive_is_skipped(tmp_path, monkeypatch):
    blocked = _write_lines(tmp_path, "audit.log.2026-w01", [
        _line(_event(1, "dispatch", task_ref="1")),
    ])
    _write_lines(tmp_path, "audit.log.2026-w02", [
        _line(_event(2, "validate", task_ref="1")),
    ])
    _write_lines(tmp_path, "audit.log", [
        _line(_event(3, "task_merged", task_ref="1")),
    ])
    original_open = Path.open

    def open_without_blocked(self, *args, **kwargs):
        if self == blocked:
            raise PermissionError("unreadable archive")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_without_blocked)
    events = read_plan_events(tmp_path, "plan", ["1"])
    assert [event["type"] for event in events] == ["validate", "task_merged"]


def test_maximum_archive_count_is_honoured(tmp_path):
    for week in range(1, 6):
        _write_lines(tmp_path, f"audit.log.2026-w{week:02d}", [
            _line(_event(week, "dispatch", task_ref="1")),
        ])
    _write_lines(tmp_path, "audit.log", [
        _line(_event(6, "dispatch", task_ref="1")),
    ])
    events = read_plan_events(tmp_path, "plan", ["1"])
    assert [datetime.fromtimestamp(event["t"], timezone.utc).second for event in events] == [
        3, 4, 5, 6,
    ]
