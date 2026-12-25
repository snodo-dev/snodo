"""Contract tests for the v11 plan_detail audit event."""

import importlib.util
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from snodo.infrastructure.cloud_interface import (
    CLOUD_INTERFACE_V9,
    CLOUD_INTERFACE_V10,
    CLOUD_INTERFACE_V11,
    CLOUD_INTERFACE_VERSION,
)
from snodo.infrastructure.cloud_sync import (
    AuditIngestBatchV11,
    _EVENT_DATA_KEYS,
    _EVENT_DATA_KEYS_V8,
    _EVENT_DATA_KEYS_V9,
    _EVENT_DATA_KEYS_V10,
    _EVENT_DATA_KEYS_V11,
    _v5_payload,
)


def _event(sequence, event_type, data):
    return {
        "sequence": sequence,
        "timestamp": "2026-12-24T12:00:00+00:00",
        "event_type": event_type,
        "project_id": "local:project",
        "scope": "local",
        "data": data,
        "previous_hash": "0" * 64,
        "event_hash": "a" * 64,
    }


def _payload(events):
    return {
        "session_id": "sess_plan_detail",
        "project_path": "/work/project",
        "display_name": "project",
        "events": events,
    }


def _detail():
    return {
        "detail_version": 1,
        "plan_name": "cloud-plan-detail",
        "intent_ref": "int_275e51",
        "truncated": False,
        "detail": {
            "plan_name": "cloud-plan-detail",
            "intent": "Show the full plan detail in the cloud app.",
            "waves": [],
            "tasks": [],
        },
    }


def _wire_event(sequence, event_type, data):
    return SimpleNamespace(
        sequence=sequence,
        timestamp="2026-12-24T12:00:00+00:00",
        event_type=event_type,
        project_id="local:project",
        data=data,
        previous_hash="0" * 64,
        event_hash="a" * 64,
    )


def test_current_interface_version_is_11():
    assert CLOUD_INTERFACE_V9 == 9
    assert CLOUD_INTERFACE_V10 == 10
    assert CLOUD_INTERFACE_V11 == 11
    assert CLOUD_INTERFACE_VERSION == 11


def test_version_10_declares_plan_graph_but_not_plan_detail():
    assert _EVENT_DATA_KEYS_V9 == _EVENT_DATA_KEYS_V8
    assert set(_EVENT_DATA_KEYS_V10) == set(_EVENT_DATA_KEYS_V9) | {"plan_graph"}
    assert "plan_detail" not in _EVENT_DATA_KEYS
    assert "plan_detail" not in _EVENT_DATA_KEYS_V10


def test_version_11_declares_plan_detail_with_its_top_level_keys():
    assert set(_EVENT_DATA_KEYS_V11) == set(_EVENT_DATA_KEYS_V10) | {"plan_detail"}
    assert set(_EVENT_DATA_KEYS_V11["plan_detail"]) == {
        "detail_version", "plan_name", "intent_ref", "truncated", "detail",
    }


def test_valid_plan_detail_example_validates_under_version_11_batch():
    payload = _payload([_event(1, "plan_detail", _detail())])
    batch = AuditIngestBatchV11.model_validate(payload)
    assert batch.events[0].event_type == "plan_detail"
    assert batch.events[0].data.plan_name == "cloud-plan-detail"


@pytest.mark.parametrize("missing", ["plan_name", "detail"])
def test_plan_detail_missing_required_field_fails_under_version_11(missing):
    invalid = _detail()
    del invalid[missing]
    with pytest.raises(ValidationError):
        AuditIngestBatchV11.model_validate(
            _payload([_event(1, "plan_detail", invalid)]),
        )


def test_plan_detail_with_non_object_detail_fails_under_version_11():
    invalid = _detail()
    invalid["detail"] = "not-an-object"
    with pytest.raises(ValidationError):
        AuditIngestBatchV11.model_validate(
            _payload([_event(1, "plan_detail", invalid)]),
        )


def test_plan_detail_held_on_version_10_and_sent_on_version_11():
    compatible = _event(1, "task_complete", {"task_ref": "t", "session_id": "s"})
    detail = _event(2, "plan_detail", _detail())
    suffix = _event(3, "transition", {"from_mode": "running", "to_mode": "idle"})
    payload = _payload([compatible, detail, suffix])

    projected = _v5_payload(payload, 10)
    assert projected == _payload([compatible])
    assert _v5_payload(payload, 11) is payload

    leading = _payload([detail, suffix])
    assert _v5_payload(leading, 10) is None


def test_plan_graph_still_held_on_version_9_and_sent_on_version_10():
    graph = _event(1, "plan_graph", {
        "graph_version": 1,
        "plan_name": "p",
        "waves": [],
    })
    detail = _event(2, "plan_detail", _detail())
    payload = _payload([graph, detail])
    assert _v5_payload(payload, 9) is None
    assert _v5_payload(payload, 10) == _payload([graph])
    assert _v5_payload(payload, 11) is payload


def test_held_plan_detail_reports_v11_reason(tmp_path):
    from snodo.infrastructure.cloud_lease import CloudLease
    from snodo.infrastructure.cloud_sync import CloudSyncDispatcher

    lease = CloudLease("jti", "token", time.time() + 3600, interface_version=10)
    event = _wire_event(1, "plan_detail", _detail())
    with patch(
        "snodo.infrastructure.cloud_lease.get_admission_lease",
        return_value=lease,
    ):
        outcome, reason, status = CloudSyncDispatcher()._post_batch(
            "sess_plan_detail", str(tmp_path), [event], "key", "https://api.test",
            lease_url="https://app.test",
        )
    assert outcome == "unsupported"
    assert reason == "Cloud interface v11 is not yet advertised; event batch held for retry"
    assert status == 10


def test_sync_at_version_10_sends_prefix_then_holds_plan_detail(tmp_path):
    from snodo.infrastructure.cloud_lease import CloudLease
    from snodo.infrastructure.cloud_sync import CloudSyncDispatcher, CloudSyncState

    events = [
        _wire_event(1, "transition", {"from_mode": "idle", "to_mode": "running"}),
        _wire_event(2, "plan_detail", _detail()),
        _wire_event(3, "transition", {"from_mode": "running", "to_mode": "idle"}),
    ]
    lease = CloudLease("jti", "token", time.time() + 3600, interface_version=10)
    delivered = []

    def accepted(_url, content, **_kwargs):
        delivered.extend(json.loads(content)["events"])
        return MagicMock(status_code=200, text="ok")

    cursor = {"value": 0}
    with (
        patch.object(CloudSyncState, "get_cursor", side_effect=lambda _sid: cursor["value"]),
        patch.object(
            CloudSyncState, "update_delivery",
            side_effect=lambda _sid, seq, *_: cursor.update(value=seq),
        ),
        patch.object(CloudSyncState, "record_attempt"),
        patch("snodo.infrastructure.cloud_lease.get_current_lease", return_value=lease),
        patch("snodo.infrastructure.cloud_lease.get_admission_lease", return_value=lease),
        patch("httpx.post", side_effect=accepted),
    ):
        result = CloudSyncDispatcher().sync(
            "sess_plan_detail", str(tmp_path), MagicMock(events=events),
            "key", "https://api.test",
        )

    assert result["synced"] == 1
    assert result["failed"] is True
    assert result["pending"] == 2
    assert result["reason"] == "Cloud interface v11 is not yet advertised; event batch held for retry"
    assert [event["sequence"] for event in delivered] == [1]


def test_sync_at_version_11_sends_whole_plan_detail_batch(tmp_path):
    from snodo.infrastructure.cloud_lease import CloudLease
    from snodo.infrastructure.cloud_sync import CloudSyncDispatcher, CloudSyncState

    events = [
        _wire_event(1, "transition", {"from_mode": "idle", "to_mode": "running"}),
        _wire_event(2, "plan_detail", _detail()),
        _wire_event(3, "transition", {"from_mode": "running", "to_mode": "idle"}),
    ]
    lease = CloudLease("jti", "token", time.time() + 3600, interface_version=11)
    delivered = []

    def accepted(_url, content, **_kwargs):
        delivered.extend(json.loads(content)["events"])
        return MagicMock(status_code=200, text="ok")

    cursor = {"value": 0}
    with (
        patch.object(CloudSyncState, "get_cursor", side_effect=lambda _sid: cursor["value"]),
        patch.object(
            CloudSyncState, "update_delivery",
            side_effect=lambda _sid, seq, *_: cursor.update(value=seq),
        ),
        patch.object(CloudSyncState, "record_attempt"),
        patch("snodo.infrastructure.cloud_lease.get_current_lease", return_value=lease),
        patch("snodo.infrastructure.cloud_lease.get_admission_lease", return_value=lease),
        patch("httpx.post", side_effect=accepted),
    ):
        result = CloudSyncDispatcher().sync(
            "sess_plan_detail", str(tmp_path), MagicMock(events=events),
            "key", "https://api.test",
        )

    assert result["synced"] == 3
    assert result["failed"] is False
    assert [event["sequence"] for event in delivered] == [1, 2, 3]


def _load_gate():
    script = Path(__file__).resolve().parents[2] / "scripts" / "enforce_audit_event_contract.py"
    spec = importlib.util.spec_from_file_location("enforce_audit_event_contract_test", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_audit_event_contract_gate_accepts_plan_detail_and_rejects_undeclared(
    tmp_path, monkeypatch, capsys,
):
    gate = _load_gate()
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    (tmp_path / "snodo").mkdir()
    fixture_dir = tmp_path / "packages" / "fixture"
    fixture_dir.mkdir(parents=True)
    fixture = fixture_dir / "emitter.py"

    fixture.write_text('audit.append_event("plan_detail", {})\n', encoding="utf-8")
    assert gate.main() == 0
    capsys.readouterr()

    fixture.write_text('audit.append_event("definitely_undeclared_event", {})\n', encoding="utf-8")
    assert gate.main() == 1
    assert "definitely_undeclared_event" in capsys.readouterr().out
