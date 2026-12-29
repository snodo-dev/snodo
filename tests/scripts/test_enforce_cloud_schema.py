"""Tests for the published cloud schema ratchet."""

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "enforce_cloud_schema.py"
spec = importlib.util.spec_from_file_location("enforce_cloud_schema", SCRIPT_PATH)
schema_check = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(schema_check)


def test_published_schemas_match_baseline():
    baseline = json.loads(
        (REPO_ROOT / "scripts" / "cloud_schema_baseline.json").read_text(),
    )
    report = schema_check.check(schema_check.published_schemas(), baseline)
    assert report.added == []
    assert report.removed == []


def test_declared_payload_field_change_fails_and_names_field(monkeypatch):
    from snodo.infrastructure.cloud_liveness import LivenessSnapshotV6

    baseline = json.loads(
        (REPO_ROOT / "scripts" / "cloud_schema_baseline.json").read_text(),
    )
    annotations = dict(LivenessSnapshotV6.__annotations__)
    annotations["new_published_field"] = str
    monkeypatch.setattr(LivenessSnapshotV6, "__annotations__", annotations)

    report = schema_check.check(schema_check.published_schemas(), baseline)

    assert ("cloud_liveness_v6", "new_published_field") in report.added


def test_published_schemas_include_v10_ingest_and_keep_v5_v6():
    schemas = schema_check.published_schemas()
    assert set(schemas) == {
        "cloud_ingest_v5",
        "cloud_liveness_v5",
        "cloud_ingest_v6",
        "cloud_liveness_v6",
        "cloud_ingest_v10",
        "cloud_liveness_v12",
        "cloud_liveness_v14",
    }
    assert "PlanGraphData" in schemas["cloud_ingest_v10"]["$defs"]
    for payload in (
        "cloud_ingest_v5",
        "cloud_liveness_v5",
        "cloud_ingest_v6",
        "cloud_liveness_v6",
        "cloud_liveness_v12",
        "cloud_liveness_v14",
    ):
        assert "PlanGraphData" not in schemas[payload]["$defs"]


def test_removed_plan_graph_field_fails_gate_and_names_field(monkeypatch, capsys):
    from typing import Union

    import cloud_payload_schema
    from snodo.infrastructure import cloud_interface, cloud_sync

    baseline = json.loads(
        (REPO_ROOT / "scripts" / "cloud_schema_baseline.json").read_text(),
    )
    reduced_keys = tuple(
        key for key in cloud_interface.PLAN_GRAPH_DATA_KEYS if key != "waves"
    )
    monkeypatch.setattr(cloud_interface, "PLAN_GRAPH_DATA_KEYS", reduced_keys)
    graph_event = cloud_interface.plan_graph_event_model()
    batch = cloud_interface.batch_model(
        "AuditIngestBatchV10",
        Union[
            *cloud_sync._V10_EVENT_MODELS[:-1],
            graph_event,
            cloud_sync.OpaqueAuditEventV10,
        ],
        cloud_sync._MAX_BATCH_SIZE,
    )
    monkeypatch.setattr(cloud_payload_schema, "AuditIngestBatchV10", batch)

    report = schema_check.check(schema_check.published_schemas(), baseline)
    assert ("cloud_ingest_v10", "PlanGraphData..waves") in report.removed

    assert schema_check.main(["--repo", str(REPO_ROOT)]) == 1
    output = capsys.readouterr().out
    assert "cloud_ingest_v10" in output
    assert "PlanGraphData..waves" in output
    assert "was removed" in output
