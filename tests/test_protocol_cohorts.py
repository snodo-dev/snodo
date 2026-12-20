"""Tests for pure protocol cohort window grouping."""

from __future__ import annotations

from datetime import datetime, timezone

from snodo.protocol_cohorts import (
    build_protocol_cohorts,
    parse_backup_instant,
    protocol_cohorts,
)


def _item(item_id, completed=None, started=None):
    return {"id": item_id, "started_at": started, "completed_at": completed}


def test_parse_backup_name_with_and_without_suffix():
    assert parse_backup_instant("protocol.yml.bak-20261217T233000Z") == datetime(
        2026, 12, 17, 23, 30, tzinfo=timezone.utc
    )
    assert parse_backup_instant("protocol.yml.bak-20261217T233000Z-1") == datetime(
        2026, 12, 17, 23, 30, tzinfo=timezone.utc
    )
    assert parse_backup_instant("protocol.yml.bak-20261217T233000Z-12") == parse_backup_instant(
        "protocol.yml.bak-20261217T233000Z"
    )


def test_boundary_ordering_ignores_input_order():
    backups = [
        "protocol.yml.bak-20261217T233000Z",
        "protocol.yml.bak-20261217T231500Z",
    ]
    result = build_protocol_cohorts(backups, [])
    assert [(w["start"], w["end"]) for w in result["windows"]] == [
        (None, "2026-12-17T23:15:00+00:00"),
        ("2026-12-17T23:15:00+00:00", "2026-12-17T23:30:00+00:00"),
        ("2026-12-17T23:30:00+00:00", None),
    ]


def test_equal_instants_and_collision_suffix_make_one_boundary():
    backups = [
        "protocol.yml.bak-20261217T233000Z",
        "protocol.yml.bak-20261217T233000Z-1",
        "protocol.yml.bak-20261217T233000Z-2",
    ]
    result = build_protocol_cohorts(backups, [])
    assert len(result["windows"]) == 2
    assert result["windows"][0]["end"] == "2026-12-17T23:30:00+00:00"
    assert result["windows"][1]["start"] == "2026-12-17T23:30:00+00:00"
    assert result["ignored_backup_count"] == 0


def test_unparsable_backup_names_are_ignored_and_counted():
    backups = [
        "protocol.yml.bak-20261217T233000Z",
        "protocol.yml.bak-not-a-timestamp",
        "other.txt",
        "protocol.yml.bak-20261399T999999Z",
    ]
    result = build_protocol_cohorts(backups, [])
    assert len(result["windows"]) == 2
    assert result["ignored_backup_count"] == 3


def test_item_on_boundary_belongs_to_later_window():
    backups = ["protocol.yml.bak-20261217T233000Z"]
    boundary = "2026-12-17T23:30:00+00:00"
    result = build_protocol_cohorts(
        backups,
        [
            _item("before", completed="2026-12-17T23:29:59Z"),
            _item("exact", completed=boundary),
            _item("after", completed="2026-12-17T23:30:01Z"),
        ],
    )
    assert result["windows"][0]["item_ids"] == ["before"]
    assert result["windows"][1]["item_ids"] == ["exact", "after"]
    assert result["unassigned_ids"] == []
    assert result["unassigned_count"] == 0


def test_missing_completion_time_is_unassigned_with_count():
    backups = ["protocol.yml.bak-20261217T233000Z"]
    result = build_protocol_cohorts(
        backups,
        [
            _item("missing"),
            _item("invalid", completed="not-a-time"),
            _item("valid", completed="2026-12-17T23:00:00Z"),
        ],
    )
    assert result["unassigned_ids"] == ["missing", "invalid"]
    assert result["unassigned_count"] == 2
    assert result["windows"][0]["item_ids"] == ["valid"]
    assert result["windows"][1]["item_ids"] == []


def test_spanning_item_is_reported_and_kept_out_of_cohorts():
    backups = [
        "protocol.yml.bak-20261217T230000Z",
        "protocol.yml.bak-20261217T233000Z",
    ]
    result = build_protocol_cohorts(
        backups,
        [
            _item(
                "spans-one",
                started="2026-12-17T22:55:00Z",
                completed="2026-12-17T23:10:00Z",
            ),
            _item(
                "spans-all",
                started="2026-12-17T22:00:00Z",
                completed="2026-12-17T23:45:00Z",
            ),
            _item(
                "inside",
                started="2026-12-17T23:05:00Z",
                completed="2026-12-17T23:20:00Z",
            ),
            _item(
                "starts-on-boundary",
                started="2026-12-17T23:30:00Z",
                completed="2026-12-17T23:40:00Z",
            ),
        ],
    )
    assert result["spanning_ids"] == ["spans-one", "spans-all"]
    assert result["spanning_count"] == 2
    assert result["windows"][0]["item_ids"] == []
    assert result["windows"][1]["item_ids"] == ["inside"]
    assert result["windows"][2]["item_ids"] == ["starts-on-boundary"]
    assert result["unassigned_count"] == 0


def test_no_backups_yields_one_unbounded_window():
    result = build_protocol_cohorts(
        [],
        [
            _item("a", completed="2026-12-17T22:00:00Z"),
            _item("b", completed="2026-12-17T23:00:00Z", started="2026-12-17T22:30:00Z"),
            _item("missing"),
        ],
    )
    assert result["windows"] == [
        {"start": None, "end": None, "item_ids": ["a", "b"]}
    ]
    assert result["unassigned_ids"] == ["missing"]
    assert result["unassigned_count"] == 1
    assert result["spanning_ids"] == []
    assert result["ignored_backup_count"] == 0


def test_accepts_backup_rows_and_object_items_and_alias():
    class Item:
        def __init__(self, task_id, completed_at):
            self.task_id = task_id
            self.completed_at = completed_at
            self.started_at = None

    backups = [{"name": "protocol.yml.bak-20261217T233000Z"}]
    items = [
        Item("before", "2026-12-17T23:00:00Z"),
        Item("after", datetime(2026, 12, 18, tzinfo=timezone.utc)),
    ]
    result = protocol_cohorts(backups, items)
    assert result == build_protocol_cohorts(backups, items)
    assert result["windows"][0]["item_ids"] == ["before"]
    assert result["windows"][1]["item_ids"] == ["after"]
