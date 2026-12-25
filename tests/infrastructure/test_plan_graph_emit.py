"""Tests for the shared plan_graph emit helper."""

import json
import os
from pathlib import Path

import yaml

from snodo.infrastructure import cloud_sync, plan_graph_emit, state
from snodo.infrastructure.plan_graph_emit import DIGESTS_FILENAME, emit_plan_graph


class FakeAuditLog:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    def append_event(self, event_type, data):
        if self.fail:
            raise RuntimeError("audit unavailable")
        self.events.append((event_type, data))
        return object()


def write_plan(root: Path, plan_name: str = "example", status: str = "pending") -> Path:
    directory = root / ".snodo" / "plans" / plan_name
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "name": plan_name,
        "intent": "Build it",
        "intent_ref": "int_123",
        "waves": [{"id": 1, "tasks": ["1.1_a"]}],
    }
    (directory / "plan.yml").write_text(yaml.safe_dump(data), encoding="utf-8")
    write_status(root, plan_name, status)
    return directory


def write_status(root: Path, plan_name: str, status: str) -> None:
    path = root / ".snodo" / "plans" / plan_name / "status.json"
    path.write_text(
        json.dumps({"tasks": {"1.1_a": {"status": status}}}), encoding="utf-8"
    )


def enable_sync(monkeypatch, enabled: bool = True) -> None:
    monkeypatch.setattr(cloud_sync, "_should_sync", lambda config=None: enabled)


def digest_file(root: Path) -> Path:
    return root / ".snodo" / DIGESTS_FILENAME


def stored_digests(root: Path) -> dict:
    return json.loads(digest_file(root).read_text(encoding="utf-8"))


def test_sync_off_appends_nothing_builds_nothing_and_writes_no_digest(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch, False)
    called = []
    monkeypatch.setattr(
        plan_graph_emit, "build_plan_graph", lambda *args, **kwargs: called.append(1)
    )
    audit_log = FakeAuditLog()

    assert emit_plan_graph(audit_log, tmp_path, "example") is False
    assert audit_log.events == []
    assert called == []
    assert not digest_file(tmp_path).exists()


def test_first_emit_appends_event_and_stores_digest(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_graph(audit_log, tmp_path, "example", queue="my-queue") is True
    assert len(audit_log.events) == 1
    event_type, data = audit_log.events[0]
    assert event_type == "plan_graph"
    assert data["plan_name"] == "example"
    assert data["queue"] == "my-queue"
    stored = stored_digests(tmp_path)
    assert list(stored) == ["example"]
    assert len(stored["example"]) == 64


def test_unchanged_graph_is_not_repeated(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_graph(audit_log, tmp_path, "example") is True
    assert emit_plan_graph(audit_log, tmp_path, "example") is False
    assert len(audit_log.events) == 1


def test_changed_status_emits_again(tmp_path, monkeypatch):
    write_plan(tmp_path, status="pending")
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_graph(audit_log, tmp_path, "example") is True
    first_digest = stored_digests(tmp_path)["example"]
    write_status(tmp_path, "example", "in_progress")

    assert emit_plan_graph(audit_log, tmp_path, "example") is True
    assert len(audit_log.events) == 2
    assert stored_digests(tmp_path)["example"] != first_digest


def test_force_emits_even_when_unchanged(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_graph(audit_log, tmp_path, "example") is True
    assert emit_plan_graph(audit_log, tmp_path, "example", force=True) is True
    assert len(audit_log.events) == 2


def test_missing_plan_returns_false_and_writes_no_digest(tmp_path, monkeypatch):
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_graph(audit_log, tmp_path, "missing") is False
    assert audit_log.events == []
    assert not digest_file(tmp_path).exists()


def test_audit_exception_returns_false_without_raising(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)

    assert emit_plan_graph(FakeAuditLog(fail=True), tmp_path, "example") is False
    assert not digest_file(tmp_path).exists()


def test_builder_exception_returns_false_without_raising(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    def explode(*args, **kwargs):
        raise RuntimeError("builder failed")

    monkeypatch.setattr(plan_graph_emit, "build_plan_graph", explode)

    assert emit_plan_graph(audit_log, tmp_path, "example") is False
    assert audit_log.events == []
    assert not digest_file(tmp_path).exists()


def test_digest_file_is_written_atomically_outside_plan_folders(tmp_path, monkeypatch):
    plan_dir = write_plan(tmp_path)
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()
    before = sorted(path.relative_to(plan_dir) for path in plan_dir.rglob("*"))
    replacements = []
    original_replace = os.replace

    def recording_replace(src, dst):
        replacements.append((Path(src), Path(dst)))
        return original_replace(src, dst)

    monkeypatch.setattr(state.os, "replace", recording_replace)

    assert emit_plan_graph(audit_log, tmp_path, "example") is True

    assert digest_file(tmp_path).is_file()
    assert digest_file(tmp_path).parent == tmp_path / ".snodo"
    assert not digest_file(tmp_path).is_relative_to(tmp_path / ".snodo" / "plans")
    assert replacements
    temp_path, target_path = replacements[-1]
    assert temp_path.parent == target_path.parent
    assert temp_path.name.endswith(".tmp")
    assert target_path == digest_file(tmp_path)
    after = sorted(path.relative_to(plan_dir) for path in plan_dir.rglob("*"))
    assert after == before
    assert not list((tmp_path / ".snodo").glob("*.tmp"))
