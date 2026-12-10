"""Tests for the assembled dashboard snapshot document."""

import json
import subprocess
import sys

from snodo.dashboard.snapshot import build_snapshot


def test_snapshot_is_json_friendly_and_has_project_sections(tmp_path):
    plan = tmp_path / ".snodo" / "plans" / "sample"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text("intent: Example\nwaves:\n  - tasks: [one]\n", encoding="utf-8")
    (plan / "status.json").write_text(
        json.dumps({"tasks": {"one": {"status": "in_progress"}}}), encoding="utf-8")
    snapshot = build_snapshot(tmp_path)
    assert json.loads(json.dumps(snapshot)) == snapshot
    assert snapshot["schema"] == "snodo.dashboard.v1"
    assert snapshot["project"] == tmp_path.name
    assert snapshot["generated_at"].endswith("+00:00")
    assert snapshot["header"] is not None and snapshot["tiles"] is not None
    assert snapshot["in_flight"][0]["name"] == "sample"
    assert snapshot["waiting"] == snapshot["outcomes"] == []
    assert snapshot["plans"][0]["name"] == "sample"
    assert snapshot["history"]["delivery"] is not None
    assert snapshot["recons"] == []


def test_failed_builder_is_none_and_reported(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("unreadable")
    monkeypatch.setattr("snodo.dashboard.snapshot_tiles.header_state", fail)
    snapshot = build_snapshot(tmp_path)
    assert snapshot["header"] is None
    assert any(note.startswith("header section failed:") for note in snapshot["notes"])
    assert json.loads(json.dumps(snapshot)) == snapshot


def test_snapshot_import_does_not_require_textual():
    code = "import sys; sys.modules['textual'] = None; import snodo.dashboard.snapshot"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_failed_liveness_section_does_not_report_idle_state(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("unreadable")

    monkeypatch.setattr("snodo.dashboard.snapshot.DashboardDataProvider.get_liveness_snapshot", fail)
    snapshot = build_snapshot(tmp_path)
    assert snapshot["header"] is None
    assert snapshot["tiles"] is None
    assert snapshot["in_flight"] is None
    assert any(note.startswith("liveness section failed:") for note in snapshot["notes"])
