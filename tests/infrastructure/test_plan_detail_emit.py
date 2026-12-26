"""Tests for the shared plan_detail emit helper."""

import json
from pathlib import Path

import yaml

from snodo.infrastructure import cloud_lease, cloud_sync, plan_detail_emit
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.plan_detail_emit import (
    DIGESTS_FILENAME,
    emit_plan_cloud_views,
    emit_plan_detail,
)


class FakeAuditLog:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    def append_event(self, event_type, data):
        if self.fail:
            raise RuntimeError("audit unavailable")
        self.events.append((event_type, data))
        return object()


def write_plan(root: Path, plan_name: str = "example", status: str = "pending",
               intent: str = "Build it") -> Path:
    directory = root / ".snodo" / "plans" / plan_name
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "name": plan_name,
        "intent": intent,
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


def set_lease(monkeypatch, interface_version):
    lease = CloudLease(
        jti="jti", token="tok", expires_at=9e12, interface_version=interface_version
    )
    monkeypatch.setattr(cloud_lease, "get_current_lease", lambda session_id=None: lease)


def no_lease(monkeypatch) -> None:
    monkeypatch.setattr(cloud_lease, "get_current_lease", lambda session_id=None: None)


def digest_file(root: Path) -> Path:
    return root / ".snodo" / DIGESTS_FILENAME


def stored_digests(root: Path) -> dict:
    return json.loads(digest_file(root).read_text(encoding="utf-8"))


def test_sync_off_returns_false_and_appends_nothing(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch, False)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is False
    assert audit_log.events == []
    assert not digest_file(tmp_path).exists()


def test_lease_interface_10_skips_without_digest(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    set_lease(monkeypatch, 10)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is False
    assert audit_log.events == []
    assert not digest_file(tmp_path).exists()


def test_lease_interface_11_appends_event_without_now(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    set_lease(monkeypatch, 11)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert len(audit_log.events) == 1
    event_type, data = audit_log.events[0]
    assert event_type == "plan_detail"
    assert data["detail_version"] == 1
    assert data["plan_name"] == "example"
    assert "now" not in data["detail"]
    assert len(stored_digests(tmp_path)["example"]) == 64


def test_unchanged_detail_is_not_repeated(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert emit_plan_detail(audit_log, tmp_path, "example") is False
    assert len(audit_log.events) == 1


def test_force_emits_again(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert emit_plan_detail(audit_log, tmp_path, "example", force=True) is True
    assert len(audit_log.events) == 2


def test_status_change_emits_again(tmp_path, monkeypatch):
    write_plan(tmp_path, status="pending")
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    write_status(tmp_path, "example", "in_progress")
    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert len(audit_log.events) == 2


def test_no_lease_still_emits(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert len(audit_log.events) == 1


def test_builder_exception_returns_false(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    def explode(*args, **kwargs):
        raise RuntimeError("builder failed")

    monkeypatch.setattr(plan_detail_emit, "build_plan_detail", explode)

    assert emit_plan_detail(audit_log, tmp_path, "example") is False
    assert audit_log.events == []
    assert not digest_file(tmp_path).exists()


def test_secret_in_intent_is_redacted_before_event(tmp_path, monkeypatch):
    write_plan(tmp_path, intent="Use sndo_supersecrettoken123")
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    _, data = audit_log.events[0]
    assert data["detail"]["intent"] == "Use [redacted]"
    assert "sndo_supersecrettoken123" not in json.dumps(data)


def test_cloud_views_calls_both_emitters_in_order(tmp_path, monkeypatch):
    calls = []

    def fake_graph(audit_log, project_root, plan_name, queue=None, force=False):
        calls.append(("graph", audit_log, project_root, plan_name, queue, force))
        return True

    def fake_detail(audit_log, project_root, plan_name, force=False):
        calls.append(("detail", audit_log, project_root, plan_name, force))
        return True

    monkeypatch.setattr(plan_detail_emit, "emit_plan_graph", fake_graph)
    monkeypatch.setattr(plan_detail_emit, "emit_plan_detail", fake_detail)
    audit_log = FakeAuditLog()

    assert emit_plan_cloud_views(audit_log, tmp_path, "example", queue="q", force=True) is None
    assert calls == [
        ("graph", audit_log, tmp_path, "example", "q", True),
        ("detail", audit_log, tmp_path, "example", True),
    ]


def test_cloud_views_detail_runs_after_graph_raises(tmp_path, monkeypatch):
    calls = []

    def boom(*args, **kwargs):
        calls.append("graph")
        raise RuntimeError("graph failed")

    def fake_detail(audit_log, project_root, plan_name, force=False):
        calls.append("detail")
        return True

    monkeypatch.setattr(plan_detail_emit, "emit_plan_graph", boom)
    monkeypatch.setattr(plan_detail_emit, "emit_plan_detail", fake_detail)
    audit_log = FakeAuditLog()

    assert emit_plan_cloud_views(audit_log, tmp_path, "example") is None
    assert calls == ["graph", "detail"]


RECONS = [
    {
        "recon_id": "rec_1",
        "created_at": 1766574000.0,
        "completed_at": 1766574100.0,
        "status": "completed",
        "agent_count": 1,
        "succeeded_agents": 1,
        "failed_agents": 0,
        "inferred": True,
    }
]


def with_recons_builder(monkeypatch, captured=None) -> None:
    real_builder = plan_detail_emit.build_plan_detail

    def build(project_root, plan_name, now_reader=None):
        detail = real_builder(project_root, plan_name, now_reader=now_reader)
        if detail is not None:
            detail["recons"] = list(RECONS)
            if captured is not None:
                captured.append(detail)
        return detail

    monkeypatch.setattr(plan_detail_emit, "build_plan_detail", build)


def test_lease_interface_12_omits_recons(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    set_lease(monkeypatch, 12)
    with_recons_builder(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    _, data = audit_log.events[0]
    assert "recons" not in data["detail"]
    assert len(stored_digests(tmp_path)["example"]) == 64


def test_lease_interface_13_includes_recons(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    set_lease(monkeypatch, 13)
    with_recons_builder(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    _, data = audit_log.events[0]
    assert data["detail"]["recons"] == RECONS


def test_lease_upgrade_from_12_to_13_emits_new_digest(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    with_recons_builder(monkeypatch)
    audit_log = FakeAuditLog()

    set_lease(monkeypatch, 12)
    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    digest_12 = stored_digests(tmp_path)["example"]

    set_lease(monkeypatch, 13)
    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert len(audit_log.events) == 2
    assert "recons" not in audit_log.events[0][1]["detail"]
    assert audit_log.events[1][1]["detail"]["recons"] == RECONS
    assert stored_digests(tmp_path)["example"] != digest_12


def test_no_lease_omits_recons(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    no_lease(monkeypatch)
    with_recons_builder(monkeypatch)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    _, data = audit_log.events[0]
    assert "recons" not in data["detail"]


def test_emitter_does_not_mutate_builder_detail(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    set_lease(monkeypatch, 12)
    captured = []
    with_recons_builder(monkeypatch, captured)
    audit_log = FakeAuditLog()

    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    assert captured[0]["recons"] == RECONS


def test_plan_without_recons_digest_unchanged_from_12_to_13(tmp_path, monkeypatch):
    write_plan(tmp_path)
    enable_sync(monkeypatch)
    audit_log = FakeAuditLog()

    set_lease(monkeypatch, 12)
    assert emit_plan_detail(audit_log, tmp_path, "example") is True
    digest_12 = stored_digests(tmp_path)["example"]

    set_lease(monkeypatch, 13)
    assert emit_plan_detail(audit_log, tmp_path, "example") is False
    assert len(audit_log.events) == 1
    assert "recons" not in audit_log.events[0][1]["detail"]
    assert stored_digests(tmp_path)["example"] == digest_12
