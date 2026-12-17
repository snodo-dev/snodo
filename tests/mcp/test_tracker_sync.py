"""Shared tracker sync runner coverage using only the in-memory tracker."""

from __future__ import annotations

import yaml
import pytest

from snodo.mcp import tracker_sync
from snodo.trackers.base import TrackerError
from snodo.trackers.memory import InMemoryTracker


class FakeRegistry:
    def __init__(self):
        self._trackers = {"memory": InMemoryTracker}

    def discover_plugins(self):
        pass

    def lookup(self, name):
        if name == "broken":
            return FailingTracker
        return self._trackers[name]


class FailingTracker(InMemoryTracker):
    def __init__(self, project_root, config):
        raise TrackerError("connection failed: tracker-secret")

    def ensure_item(self, reference, title, parent, status):
        if reference.kind == "plan":
            raise TrackerError("connection failed: tracker-secret")
        return super().ensure_item(reference, title, parent, status)


def _project(tmp_path, monkeypatch, targets=None):
    monkeypatch.setattr("snodo.trackers.registry.TrackerRegistry", FakeRegistry)
    root = tmp_path
    plan = root / ".snodo" / "plans" / "release"
    (plan / "wave_1").mkdir(parents=True)
    protocol = {
        "protocol_id": "tracker_sync_test",
        "name": "Tracker Sync Test",
        "initial_mode": "producer",
        "modes": [
            {
                "mode_id": "producer",
                "name": "Producer",
                "tools": ["plan"],
                "validators": ["quality"],
            }
        ],
        "validators": [
            {
                "validator_id": "quality",
                "validator_type": "quality",
                "tooling": {"test_command": "true"},
                "criteria": ["works"],
            }
        ],
        "integrations": targets
        if targets is not None
        else [
            {
                "category": "trackers",
                "plugin": "memory",
                "name": "one",
                "settings": {"project": "demo", "token": "tracker-secret"},
            },
            {
                "category": "trackers",
                "plugin": "memory",
                "name": "two",
                "settings": {"project": "other"},
            },
        ],
    }
    (root / ".snodo").mkdir(exist_ok=True)
    (root / ".snodo" / "protocol.yml").write_text(yaml.safe_dump(protocol))
    (plan / "plan.yml").write_text(
        yaml.safe_dump(
            {
                "name": "release",
                "intent": "Ship",
                "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_build"]}],
            }
        )
    )
    (plan / "status.json").write_text('{"tasks": {"1.1_build": "pending"}}')
    (plan / "wave_1" / "1.1_build_task.md").write_text("Build it")
    return root


def test_syncs_two_targets_with_separate_mappings(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    result = tracker_sync.sync_trackers(root, "release")
    assert result["ok"] is True
    assert len(result["results"]) == 2
    assert all(row["result"]["created"] == 3 for row in result["results"])
    mappings = (root / ".snodo" / "trackers.json").read_text()
    assert "memory:one" in mappings and "memory:two" in mappings


def test_selector_narrows_to_one_target(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    result = tracker_sync.sync_trackers(root, "release", selector="memory:two")
    assert [row["name"] for row in result["results"]] == ["two"]


def test_second_run_is_unchanged(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    tracker_sync.sync_trackers(root, "release")
    result = tracker_sync.sync_trackers(root, "release")
    assert all(row["result"]["unchanged"] == 3 for row in result["results"])


def test_dry_run_writes_no_mapping_file(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    result = tracker_sync.sync_trackers(root, "release", dry_run=True)
    assert result["ok"] is True
    assert not (root / ".snodo" / "trackers.json").exists()
    assert not (root / ".snodo" / "trackers.json.lock").exists()


def test_one_target_failure_does_not_stop_other(tmp_path, monkeypatch):
    root = _project(
        tmp_path,
        monkeypatch,
        [
            {
                "category": "trackers",
                "plugin": "broken",
                "name": "bad",
                "settings": {"token": "tracker-secret"},
            },
            {
                "category": "trackers",
                "plugin": "memory",
                "name": "good",
                "settings": {},
            },
        ],
    )
    result = tracker_sync.sync_trackers(root, "release")
    assert result["ok"] is False
    assert [row["ok"] for row in result["results"]] == [True, False] or [
        row["ok"] for row in result["results"]
    ] == [False, True]
    failed = next(row for row in result["results"] if not row["ok"])
    assert "tracker-secret" not in failed["error"]


def test_missing_plan_is_whole_call_error(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    with pytest.raises(Exception, match="Plan not found: absent"):
        tracker_sync.sync_trackers(root, "absent")


def test_no_tracker_targets_is_clear_error(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch, [])
    with pytest.raises(ValueError, match="No tracker integration targets") as excinfo:
        tracker_sync.sync_trackers(root, "release")
    message = str(excinfo.value)
    assert "protocol's integrations section" in message
    assert "integrations file (`integrations.yml`) in the snodo home" in message


def test_configured_secret_never_appears_in_failure(tmp_path, monkeypatch):
    root = _project(
        tmp_path,
        monkeypatch,
        [
            {
                "category": "trackers",
                "plugin": "broken",
                "name": "bad",
                "settings": {"token": "tracker-secret"},
            },
        ],
    )
    result = tracker_sync.sync_trackers(root, "release")
    assert "tracker-secret" not in repr(result)
    assert "[REDACTED]" in repr(result)


def test_build_plan_data_includes_specs_and_wave_composition(tmp_path):
    from snodo.compiler.models import Plan

    plan = Plan.from_dict(
        {
            "name": "release",
            "intent": "Ship",
            "waves": [
                {
                    "id": 1,
                    "depends_on": [],
                    "tasks": [
                        "1.1_usage_summary_model_rows",
                        "1.2_missing",
                        "1.3_no_intent",
                    ],
                },
                {"id": 3, "depends_on": [1, 2], "tasks": ["3.1_long"]},
            ],
        },
        {"tasks": {"1.1_usage_summary_model_rows": "completed"}},
    )
    directory = tmp_path / ".snodo" / "plans" / "release"
    (directory / "wave_1").mkdir(parents=True)
    (directory / "wave_3").mkdir()
    spec = "Files: example.py\n\nIssue paragraph.\n\nINTENT\n\nFirst line\nsecond line.\n\nAnother paragraph.\n\nEVIDENCE\nFacts.\n"
    (directory / "wave_1" / "1.1_usage_summary_model_rows_task.md").write_text(
        spec, encoding="utf-8"
    )
    (directory / "wave_1" / "1.3_no_intent_task.md").write_text(
        "EVIDENCE\nFacts.", encoding="utf-8"
    )
    (directory / "wave_3" / "3.1_long_task.md").write_text(
        "INTENT\n\n" + "x" * 31000, encoding="utf-8"
    )

    data = tracker_sync.build_plan_data(tmp_path, plan)
    assert data["name"] == "release" and data["intent"] == "Ship"
    assert data["statuses"]["1.1_usage_summary_model_rows"] == "completed"
    wave, later = data["waves"]
    assert wave["id"] == 1 and wave["depends_on"] == []
    assert wave["tasks"][0] == {
        "id": "1.1_usage_summary_model_rows",
        "status": "completed",
        "title": "1.1 usage summary model rows",
        "description": spec,
    }
    assert "description" not in wave["tasks"][1]
    assert wave["description"] == (
        "Depends on: nothing\n\nTasks:\n- 1.1 usage summary model rows: First line second line.\n- 1.2 missing\n- 1.3 no intent"
    )
    assert (
        later["description"]
        == "Depends on: Wave 1, Wave 2\n\nTasks:\n- 3.1 long: " + "x" * 200
    )
    description = later["tasks"][0]["description"]
    assert len(description) <= 30000
    assert description.endswith("\n[Task specification shortened.]")


def test_unreadable_spec_has_no_description(tmp_path):
    from snodo.compiler.models import Plan

    plan = Plan.from_dict(
        {
            "name": "release",
            "intent": "Ship",
            "waves": [{"id": 1, "tasks": ["1.1_bad"]}],
        }
    )
    path = tmp_path / ".snodo" / "plans" / "release" / "wave_1" / "1.1_bad_task.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff")
    task = tracker_sync.build_plan_data(tmp_path, plan)["waves"][0]["tasks"][0]
    assert "description" not in task
