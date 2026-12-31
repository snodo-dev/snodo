"""Interface 16 reports a running review like a recon."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from snodo.infrastructure.cloud_interface import (
    CLOUD_INTERFACE_V15,
    CLOUD_INTERFACE_V16,
    CLOUD_INTERFACE_VERSION,
)
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.cloud_sync import (
    AuditIngestBatchV11,
    CloudSyncDispatcher,
    _EVENT_DATA_KEYS_V11,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _event(sequence, event_type, data):
    return {
        "sequence": sequence,
        "timestamp": "2026-12-31T12:00:00+00:00",
        "event_type": event_type,
        "project_id": "local:project",
        "scope": "local",
        "data": data,
        "previous_hash": "0" * 64,
        "event_hash": "a" * 64,
    }


def _payload(events):
    return {
        "session_id": "sess_review_cloud",
        "project_path": "/work/project",
        "display_name": "project",
        "events": events,
    }


def _wire_event(sequence, event_type, data):
    return SimpleNamespace(
        sequence=sequence,
        timestamp="2026-12-31T12:00:00+00:00",
        event_type=event_type,
        project_id="local:project",
        data=data,
        previous_hash="0" * 64,
        event_hash="a" * 64,
    )


def _review_started_data():
    return {
        "recon_id": "review_0123456789ab",
        "query": "",
        "paths": [],
        "agent_count": 2,
        "agent_models": [["model-a"], ["model-b"]],
        "session_id": "",
        "created_at": 1.0,
        "kind": "review",
        "base": "abc1234",
        "head": "def5678",
        "origin": "ci",
    }


def _review_completed_data():
    return {
        "recon_id": "review_0123456789ab",
        "status": "complete",
        "succeeded_agents": 2,
        "failed_agents": 0,
        "duration": 1.0,
        "completed_at": 2.0,
        "summary": "",
        "kind": "review",
        "finding_count": 3,
    }


def _recon_started_data():
    return {
        "recon_id": "recon_4c2d",
        "query": "What does this code do?",
        "paths": ["src/"],
        "agent_count": 1,
        "agent_models": [["model-a"]],
        "session_id": "sess_recon",
        "created_at": 1.0,
    }


def _recon_completed_data():
    return {
        "recon_id": "recon_4c2d",
        "status": "complete",
        "succeeded_agents": 1,
        "failed_agents": 0,
        "duration": 1.0,
        "completed_at": 2.0,
        "summary": "The answer.",
    }


def _post_at(interface_version, events):
    lease = CloudLease(
        "jti-review", "lease-token", 9e12,
        interface_version=interface_version,
    )
    delivered = []

    def accepted(_url, content, **_kwargs):
        delivered.extend(json.loads(content)["events"])
        return MagicMock(status_code=200, text="ok")

    with (
        patch("snodo.infrastructure.cloud_lease.get_admission_lease", return_value=lease),
        patch("httpx.post", side_effect=accepted),
    ):
        outcome, reason, _ = CloudSyncDispatcher()._post_batch(
            "sess_review_cloud", "/work/project", events, "key", "https://api.test",
            lease_url="https://app.test",
        )
    assert outcome == "delivered", reason
    return delivered


def test_current_interface_version_is_16():
    assert CLOUD_INTERFACE_V15 == 15
    assert CLOUD_INTERFACE_V16 == 16
    assert CLOUD_INTERFACE_VERSION == 16


def test_review_fields_are_declared_on_the_two_recon_events():
    assert {
        "kind", "base", "head", "pull_request", "origin",
    } <= set(_EVENT_DATA_KEYS_V11["recon_started"])
    assert {"kind", "finding_count"} <= set(
        _EVENT_DATA_KEYS_V11["recon_completed"],
    )


def test_review_events_pass_the_declared_shape_and_reach_the_cloud_payload():
    started = _event(1, "recon_started", _review_started_data())
    completed = _event(2, "recon_completed", _review_completed_data())

    batch = AuditIngestBatchV11.model_validate(_payload([started, completed]))
    assert batch.events[0].data.kind == "review"
    assert batch.events[0].data.query == ""
    assert batch.events[0].data.paths == []
    assert batch.events[0].data.base == "abc1234"
    assert batch.events[0].data.head == "def5678"
    assert batch.events[0].data.origin == "ci"
    assert batch.events[1].data.kind == "review"
    assert batch.events[1].data.finding_count == 3
    assert not hasattr(batch.events[1].data, "answers")

    delivered = _post_at(16, [
        _wire_event(1, "recon_started", _review_started_data()),
        _wire_event(2, "recon_completed", _review_completed_data()),
    ])
    assert delivered[0]["data"]["kind"] == "review"
    assert delivered[0]["data"]["base"] == "abc1234"
    assert delivered[0]["data"]["head"] == "def5678"
    assert delivered[0]["data"]["origin"] == "ci"
    assert delivered[0]["data"]["query"] == ""
    assert delivered[0]["data"]["paths"] == []
    assert "pull_request" not in delivered[0]["data"]
    assert delivered[1]["data"]["kind"] == "review"
    assert delivered[1]["data"]["finding_count"] == 3
    assert delivered[1]["data"]["summary"] == ""
    assert "answers" not in delivered[1]["data"]


def test_review_can_name_a_pull_request_instead_of_commits():
    data = _review_started_data()
    data.pop("base")
    data.pop("head")
    data["pull_request"] = 1234
    data["origin"] = "local"

    batch = AuditIngestBatchV11.model_validate(_payload([
        _event(1, "recon_started", data),
    ]))
    assert batch.events[0].data.pull_request == 1234
    assert batch.events[0].data.origin == "local"


def test_recon_events_are_unchanged():
    started = _event(1, "recon_started", _recon_started_data())
    completed = _event(2, "recon_completed", _recon_completed_data())

    AuditIngestBatchV11.model_validate(_payload([started, completed]))
    for event in (started, completed):
        assert not {
            "kind", "base", "head", "pull_request", "origin", "finding_count",
        } & set(event["data"])

    delivered = _post_at(16, [
        _wire_event(1, "recon_started", _recon_started_data()),
        _wire_event(2, "recon_completed", _recon_completed_data()),
    ])
    assert delivered[0]["data"] == _recon_started_data()
    assert delivered[1]["data"] == _recon_completed_data()


def test_cloud_schema_check_passes_with_the_new_baseline():
    script = REPO_ROOT / "scripts" / "enforce_cloud_schema.py"
    spec = importlib.util.spec_from_file_location(
        "enforce_cloud_schema_interface_16", script,
    )
    gate = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(gate)
    baseline = json.loads(
        (REPO_ROOT / "scripts" / "cloud_schema_baseline.json").read_text(),
    )
    report = gate.check(gate.published_schemas(), baseline)
    assert report.added == []
    assert report.removed == []
    assert gate.main(["--repo", str(REPO_ROOT)]) == 0
