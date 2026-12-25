"""Contract tests for the v10 plan_graph audit event."""

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from snodo.infrastructure.cloud_interface import (
    CLOUD_INTERFACE_V9,
    CLOUD_INTERFACE_V10,
    CLOUD_INTERFACE_VERSION,
)
from snodo.infrastructure.cloud_sync import (
    AuditIngestBatchV10,
    _EVENT_DATA_KEYS,
    _EVENT_DATA_KEYS_V8,
    _EVENT_DATA_KEYS_V9,
    _EVENT_DATA_KEYS_V10,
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
        "session_id": "sess_plan_graph",
        "project_path": "/work/project",
        "display_name": "project",
        "events": events,
    }


def _graph():
    return {
        "graph_version": 1,
        "plan_name": "cloud-plan-graph",
        "intent_ref": "int_275e51",
        "intent": "Show every plan as a graph in the cloud app.",
        "queue": None,
        "integration_branch": "plan/cloud-plan-graph/integration",
        "waves": [
            {
                "wave_id": "1",
                "depends_on": [],
                "tasks": [{
                    "task_ref": "1.1_builder-core",
                    "title": "Build the plan graph data structure",
                    "files": ["plan_graph.py"],
                    "status": "completed",
                    "attempts": [{
                        "started_at": "2026-12-24T11:00:00+00:00",
                        "completed_at": "2026-12-24T11:10:00+00:00",
                        "status": "completed",
                        "halt_type": None,
                    }],
                    "job_id": "j_0123abcd",
                    "merge_sha": "a" * 40,
                    "coder": {"name": "opencode", "model": "openai/gpt-5"},
                    "validators": [{
                        "id": "quality",
                        "category": "quality",
                        "model": "openai/gpt-5-mini",
                        "decided_by": "jev",
                        "probability": 0.82,
                        "outcome": "pass",
                    }],
                }],
            },
            {
                "wave_id": "2",
                "depends_on": ["1"],
                "tasks": [],
            },
        ],
    }


def test_current_interface_version_is_10():
    assert CLOUD_INTERFACE_V9 == 9
    assert CLOUD_INTERFACE_V10 == 10
    assert CLOUD_INTERFACE_VERSION == 12


def test_version_9_declares_the_same_events_as_version_8():
    assert _EVENT_DATA_KEYS_V9 == _EVENT_DATA_KEYS_V8
    assert "plan_graph" not in _EVENT_DATA_KEYS
    assert "plan_graph" not in _EVENT_DATA_KEYS_V9


def test_version_10_declares_plan_graph_with_its_top_level_keys():
    assert set(_EVENT_DATA_KEYS_V10) == set(_EVENT_DATA_KEYS_V9) | {"plan_graph"}
    assert set(_EVENT_DATA_KEYS_V10["plan_graph"]) == {
        "graph_version", "plan_name", "intent_ref", "intent", "queue",
        "integration_branch", "truncated", "waves",
    }


def test_valid_plan_graph_example_validates_under_version_10_batch():
    payload = _payload([_event(1, "plan_graph", _graph())])
    batch = AuditIngestBatchV10.model_validate(payload)
    assert batch.events[0].event_type == "plan_graph"


def test_plan_graph_with_wrong_nested_type_fails_under_version_10():
    invalid = _graph()
    invalid["waves"][0]["tasks"][0]["validators"] = "not-a-list"
    with pytest.raises(ValidationError):
        AuditIngestBatchV10.model_validate(_payload([_event(1, "plan_graph", invalid)]))


def test_plan_graph_held_on_version_9_and_sent_on_version_10():
    compatible = _event(1, "task_complete", {"task_ref": "t", "session_id": "s"})
    graph = _event(2, "plan_graph", _graph())
    suffix = _event(3, "transition", {"from_mode": "running", "to_mode": "idle"})
    payload = _payload([compatible, graph, suffix])

    projected = _v5_payload(payload, 9)
    assert projected == _payload([compatible])
    assert _v5_payload(payload, 10) is payload

    leading = _payload([graph, suffix])
    assert _v5_payload(leading, 9) is None


def test_existing_events_project_unchanged_for_versions_5_to_8():
    legacy = _payload([_event(1, "task_complete", {"task_ref": "t", "session_id": "s"})])
    for version in (5, 6, 7, 8):
        assert _v5_payload(legacy, version) == legacy

    with_job = _payload([_event(1, "task_complete", {
        "task_ref": "t", "session_id": "s", "job_id": "j_0123abcd",
    })])
    assert _v5_payload(with_job, 5) is None
    assert _v5_payload(with_job, 6) is None
    assert _v5_payload(with_job, 7) is None
    assert _v5_payload(with_job, 8) == with_job


def _load_gate():
    script = Path(__file__).resolve().parents[2] / "scripts" / "enforce_audit_event_contract.py"
    spec = importlib.util.spec_from_file_location("enforce_audit_event_contract_test", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_audit_event_contract_gate_accepts_plan_graph_and_rejects_undeclared(
    tmp_path, monkeypatch, capsys,
):
    gate = _load_gate()
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    (tmp_path / "snodo").mkdir()
    fixture_dir = tmp_path / "packages" / "fixture"
    fixture_dir.mkdir(parents=True)
    fixture = fixture_dir / "emitter.py"

    fixture.write_text('audit.append_event("plan_graph", {})\n', encoding="utf-8")
    assert gate.main() == 0
    capsys.readouterr()

    fixture.write_text('audit.append_event("definitely_undeclared_event", {})\n', encoding="utf-8")
    assert gate.main() == 1
    assert "definitely_undeclared_event" in capsys.readouterr().out
