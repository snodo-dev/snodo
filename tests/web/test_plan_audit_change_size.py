"""Change-size fields in compact plan audit events."""

import json

import pytest

from snodo.infrastructure.plan_audit_events import read_plan_events


SIZE_FIELDS = ("files_changed", "insertions", "deletions")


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
