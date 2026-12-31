"""Tests for the published engine-to-cloud interface."""

import json

import pytest
from jsonschema import ValidationError, validate
from typer.testing import CliRunner

from snodo.cli.commands.cloud_cmd import app
from snodo.infrastructure.cloud_sync import _aggregate_usage, _v5_payload


def test_cloud_schema_validates_real_snapshot_and_event_batch():
    result = CliRunner().invoke(app, ["schema", "--json"])

    assert result.exit_code == 0
    publication = json.loads(result.stdout)
    assert publication["interface_version"] == 16

    payloads = publication["payloads"]
    batch = {
        "session_id": "sess_schema",
        "project_path": "/work/project",
        "display_name": "project",
        "events": [{
            "sequence": 1,
            "timestamp": "2026-09-17T12:00:00+00:00",
            "event_type": "transition",
            "project_id": "local:project",
            "scope": "local",
            "data": {"status": "running"},
            "previous_hash": "0" * 64,
            "event_hash": "a" * 64,
        }],
    }
    snapshot = {
        "session_id": "sess_schema",
        "project_id": "local:project",
        "scope": "local",
        "display_name": "project",
        "run_started_at": None,
        "plans": [],
        "tasks": [],
        "jobs": [],
        "task_status_counts": {"running": 1},
        "job_status_counts": {},
        "last_event": {"event_type": "transition", "timestamp": "2026-09-17T12:00:00+00:00"},
        "last_activity_at": None,
        "snapshot_at": "2026-09-17T12:00:01+00:00",
    }

    validate(batch, payloads["cloud_ingest"])
    resumed_batch = {**batch, "events": [{**batch["events"][0],
        "event_type": "session_resumed", "data": {"previous_mode": "running"}}]}
    validate(resumed_batch, payloads["cloud_ingest"])
    historical_batch = {**batch, "events": [{**batch["events"][0],
        "event_type": "legacy_event_from_old_release", "data": {"old_field": "kept"}}]}
    validate(historical_batch, payloads["cloud_ingest"])
    validate(snapshot, payloads["cloud_liveness"])
    validate(batch, publication["payloads_by_version"]["5"]["cloud_ingest"])
    validate({
        "schema": "snodo.run-record",
        "version": 1,
        "record": {"task_id": "task_schema", "completed_at": 1.0},
    }, payloads["run_record"])


def test_v7_usage_is_pinned_and_older_interfaces_hold_hash_chain():
    record = {
        "role": "coder", "task_ref": "task_x_fix_1", "attempt": 1,
        "model": "asked-model", "outcome": "succeeded",
        "input_tokens": None, "output_tokens": 12, "cost_usd": None,
    }
    event = {
        "sequence": 1, "timestamp": "2026-09-17T12:00:00+00:00",
        "event_type": "task_complete", "project_id": "local:project",
        "scope": "local", "data": {"task_ref": "task_x", "usage": [record]},
        "previous_hash": "0" * 64, "event_hash": "a" * 64,
    }
    payload = {"session_id": "s", "project_path": "/work", "display_name": "work", "events": [event]}
    assert _v5_payload(payload, 5) is None
    assert _v5_payload(payload, 6) is None
    assert _v5_payload(payload, 7) == payload


def test_v8_task_job_id_is_optional_and_older_interfaces_hold_chain():
    from snodo.infrastructure.cloud_sync import AuditIngestBatchV8

    base = {
        "sequence": 1, "timestamp": "2026-09-17T12:00:00+00:00",
        "event_type": "task_complete", "project_id": "local:project",
        "scope": "local", "data": {"task_ref": "task_a", "session_id": "s"},
        "previous_hash": "0" * 64, "event_hash": "a" * 64,
    }
    legacy_payload = {"session_id": "s", "project_path": "/work", "display_name": "work", "events": [base]}
    AuditIngestBatchV8.model_validate(legacy_payload)
    with_job = {**base, "data": {**base["data"], "job_id": "j_plain123"}}
    payload = {**legacy_payload, "events": [with_job]}
    AuditIngestBatchV8.model_validate(payload)
    assert _v5_payload(payload, 7) is None
    assert _v5_payload(payload, 8) == payload

    estimated = _aggregate_usage([
        {"model": "m", "input_tokens": 1, "output_tokens": 2,
         "cost": 0.01, "cost_source": "estimate", "outcome": "success"},
    ], "coder", task_ref="task_x_fix_1", attempt=1)
    assert estimated["attempt"] == 1
    assert estimated["cost_usd"] is None
    assert estimated["input_tokens"] == 1

    unknown = _aggregate_usage([
        {"model": "m", "input_tokens": None, "output_tokens": 2,
         "cost": None, "cost_source": None, "outcome": "success"},
        {"model": "m", "input_tokens": 4, "output_tokens": 3,
         "cost": 0.02, "cost_source": "provider", "outcome": "success"},
    ], "coder", task_ref="task_x", attempt=0)
    assert unknown["input_tokens"] is None
    assert unknown["cost_usd"] is None


def test_cloud_schema_declares_every_event_data_key_from_contract():
    result = CliRunner().invoke(app, ["schema", "--json"])
    publication = json.loads(result.stdout)
    ingest = publication["payloads"]["cloud_ingest"]

    expected = {
        "project_announced": {"project_id", "scope", "display_name"},
        "readiness_checked": {"project_id", "scope", "display_name", "protocol_id", "score", "total_checks", "passed_checks", "repository_findings_count", "workstation_findings_count", "findings"},
        "dispatch": {"task_ref", "mode", "token_id", "artifacts_count"},
        "work_already_present": {"task_ref", "base_ref", "artifacts_count", "files"},
        "governance_check": {"task_ref", "mode", "constraints_checked"},
        "validate": {"phase", "task_ref", "validators_invoked", "results", "outcome", "policy_decision", "usage"},
        "task_classified": {"task_ref", "flow_type", "wave_id", "task_summary"},
        "wave_created": {"wave_id", "feature_description"},
        "task_complete": {"task_ref", "artifacts", "session_id", "commit", "change_size", "usage"},
        "task_merged": {"task_ref", "branch", "merge_sha", "spec", "session_id"},
        "halt": {"task_ref", "reason", "blocker_validators", "halt_type", "raw_halt_type", "usage"},
        "transition": {"from_mode", "to_mode", "task_ref"},
        "token_consumed": {"task_ref", "session_id"},
        "post_validation_route": {"decision", "task_ref"},
        "post_validate_bypassed": {"mode", "reason", "task_ref"},
        "session_started": {"session_id", "mode", "project_root"},
        "session_task_changed": {"old_task", "new_task"},
        "session_decision_updated": {"key", "value"},
        "recovery_resolved": {"depth", "attempts_used"},
        "recovery_internal_error": {"depth", "error"},
        "execution_failed": {"error", "task_ref"},
        "verification_executed": {"command", "commit", "returncode", "outcome", "validator_id", "working_directory", "output_tail"},
        "coder_test_run": {"command_type", "exit_code", "test_path", "turn_index", "job_id"},
        "test_modified": {"mutations", "task_id", "job_id"},
        "unverified_merge_blocked": {"task_ref", "branch", "target_commit", "reason", "session_id"},
    }
    item_schema = ingest["properties"]["events"]["items"]
    branches = item_schema["oneOf"] if "oneOf" in item_schema else item_schema["anyOf"]
    by_type = {
        ingest["$defs"][branch["$ref"].split("/")[-1]]["properties"]["event_type"]["const"]:
        ingest["$defs"][branch["$ref"].split("/")[-1]]
        for branch in branches
        if "const" in ingest["$defs"][branch["$ref"].split("/")[-1]]["properties"]["event_type"]
    }

    assert set(expected) <= set(by_type)
    for event_type, keys in expected.items():
        data = by_type[event_type]["properties"]["data"]
        data_schema = ingest["$defs"][data["$ref"].split("/")[-1]]
        assert keys <= set(data_schema["properties"])

    envelope = ingest["$defs"]
    event_branches = [
        value for name, value in envelope.items()
        if name.endswith("Event") and name != "OpaqueAuditEvent"
    ]
    assert len(event_branches) == len(by_type)
    assert all(branch["properties"]["timestamp"]["type"] == "string" for branch in event_branches)
    assert all(branch["properties"]["scope"]["enum"] == ["", "local", "remote"] for branch in event_branches)
    opaque = next(name for name in envelope if name.startswith("OpaqueAuditEvent"))
    assert "not" in envelope[opaque]["properties"]["event_type"]


def test_v6_schema_publishes_wave_one_shapes_and_accepts_v5_events():
    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    v6 = publication["payloads"]
    ingest = v6["cloud_ingest"]
    item_schema = ingest["properties"]["events"]["items"]
    branches = item_schema.get("oneOf", item_schema.get("anyOf"))
    by_type = {
        ingest["$defs"][branch["$ref"].split("/")[-1]]["properties"]["event_type"]["const"]:
        ingest["$defs"][branch["$ref"].split("/")[-1]]
        for branch in branches
        if "const" in ingest["$defs"][branch["$ref"].split("/")[-1]]["properties"]["event_type"]
    }
    for event_type, keys in {
        "recon_started": {"recon_id", "query", "paths", "agent_count", "agent_models", "session_id", "created_at"},
        "recon_completed": {"recon_id", "status", "succeeded_agents", "failed_agents", "duration", "completed_at", "summary"},
        "task_merged": {"base_sha", "commit_count", "commits", "files_changed", "insertions", "deletions", "plan_name", "plan_wave"},
        "task_unmerged": {"task_ref", "branch", "reason", "session_id", "plan_name", "plan_wave"},
        "plan_proposed": {"intent"},
        "plan_run": {"intent"},
        "task_classified": {"plan_name", "plan_wave"},
        "dispatch": {"plan_name", "plan_wave"},
        "task_complete": {"plan_name", "plan_wave"},
        "halt": {"plan_name", "plan_wave"},
        "disagreement_escalated": {"task_ref", "phase", "policy", "plan_name", "plan_wave"},
    }.items():
        data_schema = ingest["$defs"][by_type[event_type]["properties"]["data"]["$ref"].split("/")[-1]]
        assert keys <= set(data_schema["properties"])

    liveness = v6["cloud_liveness"]
    assert "recons" in liveness["properties"]
    plan = liveness["$defs"][liveness["properties"]["plans"]["items"]["$ref"].split("/")[-1]]
    assert "queue" in plan["properties"]

    legacy = {
        "session_id": "sess_schema", "project_path": "/work/project", "display_name": "project",
        "events": [{
            "sequence": 1, "timestamp": "2026-09-17T12:00:00+00:00", "event_type": "task_merged",
            "project_id": "local:project", "scope": "local",
            "data": {"task_ref": "1.1", "branch": "work", "merge_sha": "a" * 40, "spec": "spec", "session_id": "sess_schema"},
            "previous_hash": "0" * 64, "event_hash": "a" * 64,
        }, {
            "sequence": 2, "timestamp": "2026-09-17T12:01:00+00:00", "event_type": "plan_run",
            "project_id": "local:project", "scope": "local",
            "data": {"plan_name": "p1", "waves": [], "trigger": "cli"},
            "previous_hash": "a" * 64, "event_hash": "b" * 64,
        }],
    }
    validate(legacy, ingest)
    plan_data = by_type["plan_run"]["properties"]["data"]["$ref"].split("/")[-1]
    assert {"plan_name", "waves", "trigger", "queue", "job_id", "mode"} <= set(ingest["$defs"][plan_data]["properties"])

    v5 = publication["payloads_by_version"]["5"]["cloud_ingest"]
    v5_items = v5["properties"]["events"]["items"]
    v5_branches = v5_items.get("oneOf", v5_items.get("anyOf"))
    v5_types = {
        v5["$defs"][branch["$ref"].split("/")[-1]]["properties"]["event_type"]["const"]:
        v5["$defs"][branch["$ref"].split("/")[-1]]
        for branch in v5_branches
        if "const" in v5["$defs"][branch["$ref"].split("/")[-1]]["properties"]["event_type"]
    }
    assert "recon_started" not in v5_types
    v5_escalation = v5["$defs"][v5_types["disagreement_escalated"]["properties"]["data"]["$ref"].split("/")[-1]]
    assert not v5_escalation["properties"]
    v5_merged = v5["$defs"][v5_types["task_merged"]["properties"]["data"]["$ref"].split("/")[-1]]
    assert set(v5_merged["properties"]) == {"task_ref", "branch", "merge_sha", "spec", "session_id"}


def test_cloud_schema_lists_versions_8_to_10_and_current_ingest_is_v10():
    from pydantic import TypeAdapter

    from snodo.infrastructure.cloud_sync import (
        AuditIngestBatch,
        AuditIngestBatchV6,
        AuditIngestBatchV7,
        AuditIngestBatchV8,
        AuditIngestBatchV9,
        AuditIngestBatchV10,
        AuditIngestBatchV11,
    )

    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    by_version = publication["payloads_by_version"]
    assert {"8", "9", "10", "11"} <= set(by_version)
    current_ingest = publication["payloads"]["cloud_ingest"]
    assert current_ingest == by_version["11"]["cloud_ingest"]
    assert current_ingest == TypeAdapter(AuditIngestBatchV11).json_schema()

    expected_models = {
        "5": AuditIngestBatch,
        "6": AuditIngestBatchV6,
        "7": AuditIngestBatchV7,
        "8": AuditIngestBatchV8,
        "9": AuditIngestBatchV9,
    }
    for version, model in expected_models.items():
        assert by_version[version]["cloud_ingest"] == TypeAdapter(model).json_schema()
        assert "PlanGraphData" not in by_version[version]["cloud_ingest"]["$defs"]
    assert by_version["10"]["cloud_ingest"] == TypeAdapter(AuditIngestBatchV10).json_schema()
    assert "PlanGraphData" in by_version["10"]["cloud_ingest"]["$defs"]
    assert "PlanGraphData" in publication["payloads"]["cloud_ingest"]["$defs"]
    assert "PlanDetailData" in publication["payloads"]["cloud_ingest"]["$defs"]


def test_cloud_schema_lists_versions_5_to_12_and_current_ingest_is_v11():
    from pydantic import TypeAdapter

    from snodo.infrastructure.cloud_liveness import LivenessSnapshot, LivenessSnapshotV6
    from snodo.infrastructure.cloud_sync import (
        AuditIngestBatch,
        AuditIngestBatchV6,
        AuditIngestBatchV7,
        AuditIngestBatchV8,
        AuditIngestBatchV9,
        AuditIngestBatchV10,
        AuditIngestBatchV11,
    )
    from snodo.infrastructure.liveness_shapes_v12 import LivenessSnapshotV12

    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    by_version = publication["payloads_by_version"]
    assert {"5", "6", "7", "8", "9", "10", "11", "12"} <= set(by_version)
    current_ingest = publication["payloads"]["cloud_ingest"]
    assert current_ingest == by_version["11"]["cloud_ingest"]
    assert current_ingest == by_version["12"]["cloud_ingest"]
    assert current_ingest == TypeAdapter(AuditIngestBatchV11).json_schema()
    assert by_version["12"]["cloud_liveness"] == TypeAdapter(LivenessSnapshotV12).json_schema()

    expected_models = {
        "5": AuditIngestBatch,
        "6": AuditIngestBatchV6,
        "7": AuditIngestBatchV7,
        "8": AuditIngestBatchV8,
        "9": AuditIngestBatchV9,
    }
    for version, model in expected_models.items():
        assert by_version[version]["cloud_ingest"] == TypeAdapter(model).json_schema()
        assert "PlanGraphData" not in by_version[version]["cloud_ingest"]["$defs"]
    assert by_version["10"]["cloud_ingest"] == TypeAdapter(AuditIngestBatchV10).json_schema()
    assert "PlanGraphData" in by_version["10"]["cloud_ingest"]["$defs"]
    assert by_version["11"]["cloud_ingest"] == TypeAdapter(AuditIngestBatchV11).json_schema()
    assert "PlanDetailData" in by_version["11"]["cloud_ingest"]["$defs"]
    assert "PlanGraphData" in publication["payloads"]["cloud_ingest"]["$defs"]
    assert "PlanDetailData" in publication["payloads"]["cloud_ingest"]["$defs"]

    assert by_version["5"]["cloud_liveness"] == TypeAdapter(LivenessSnapshot).json_schema()
    v6_liveness = TypeAdapter(LivenessSnapshotV6).json_schema()
    for version in ("6", "7", "8", "9", "10", "11"):
        assert by_version[version]["cloud_liveness"] == v6_liveness


def test_cloud_schema_lists_versions_5_to_13_and_current_ingest_is_v11():
    from pydantic import TypeAdapter

    from snodo.infrastructure.cloud_sync import AuditIngestBatchV11
    from snodo.infrastructure.liveness_shapes_v12 import LivenessSnapshotV12

    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    by_version = publication["payloads_by_version"]
    assert {"5", "6", "7", "8", "9", "10", "11", "12", "13"} <= set(by_version)
    assert {"12", "13"} <= set(by_version)
    current_ingest = publication["payloads"]["cloud_ingest"]
    assert current_ingest == by_version["11"]["cloud_ingest"]
    assert current_ingest == by_version["13"]["cloud_ingest"]
    assert current_ingest == TypeAdapter(AuditIngestBatchV11).json_schema()
    assert by_version["12"]["cloud_liveness"] == TypeAdapter(LivenessSnapshotV12).json_schema()
    assert by_version["13"]["cloud_liveness"] == TypeAdapter(LivenessSnapshotV12).json_schema()
    assert by_version["13"]["cloud_ingest"] == TypeAdapter(AuditIngestBatchV11).json_schema()
    assert by_version["13"]["cloud_liveness"] == TypeAdapter(LivenessSnapshotV12).json_schema()


def test_cloud_schema_lists_versions_5_to_15_and_publishes_agent_progress():
    from pydantic import TypeAdapter

    from snodo.infrastructure.cloud_liveness import LivenessSnapshot, LivenessSnapshotV6
    from snodo.infrastructure.cloud_sync import (
        AuditIngestBatch,
        AuditIngestBatchV6,
        AuditIngestBatchV7,
        AuditIngestBatchV8,
        AuditIngestBatchV9,
        AuditIngestBatchV10,
        AuditIngestBatchV11,
    )
    from snodo.infrastructure.liveness_shapes_v12 import LivenessSnapshotV12
    from snodo.infrastructure.liveness_shapes_v14 import LivenessSnapshotV14

    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    assert publication["interface_version"] == 16
    by_version = publication["payloads_by_version"]
    assert {"5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16"} <= set(by_version)
    current_ingest = publication["payloads"]["cloud_ingest"]
    assert current_ingest == by_version["11"]["cloud_ingest"]
    assert current_ingest == by_version["13"]["cloud_ingest"]
    assert current_ingest == by_version["14"]["cloud_ingest"]
    assert current_ingest == by_version["15"]["cloud_ingest"]
    assert current_ingest == by_version["16"]["cloud_ingest"]
    assert current_ingest == TypeAdapter(AuditIngestBatchV11).json_schema()
    current_liveness = publication["payloads"]["cloud_liveness"]
    assert current_liveness == by_version["14"]["cloud_liveness"]
    assert current_liveness == by_version["15"]["cloud_liveness"]
    assert current_liveness == by_version["16"]["cloud_liveness"]
    assert current_liveness == TypeAdapter(LivenessSnapshotV14).json_schema()
    assert by_version["14"]["cloud_ingest"] == TypeAdapter(AuditIngestBatchV11).json_schema()
    assert by_version["14"]["cloud_liveness"] == TypeAdapter(LivenessSnapshotV14).json_schema()

    # Versions 5 to 14 keep exactly their published schemas.
    assert by_version["5"]["cloud_liveness"] == TypeAdapter(LivenessSnapshot).json_schema()
    assert by_version["5"]["cloud_ingest"] == TypeAdapter(AuditIngestBatch).json_schema()
    v6_liveness = TypeAdapter(LivenessSnapshotV6).json_schema()
    for version in ("6", "7", "8", "9", "10", "11"):
        assert by_version[version]["cloud_liveness"] == v6_liveness
    v12_liveness = TypeAdapter(LivenessSnapshotV12).json_schema()
    assert by_version["12"]["cloud_liveness"] == v12_liveness
    assert by_version["13"]["cloud_liveness"] == v12_liveness
    v6_ingest = TypeAdapter(AuditIngestBatchV6).json_schema()
    v7_ingest = TypeAdapter(AuditIngestBatchV7).json_schema()
    v8_ingest = TypeAdapter(AuditIngestBatchV8).json_schema()
    v9_ingest = TypeAdapter(AuditIngestBatchV9).json_schema()
    v10_ingest = TypeAdapter(AuditIngestBatchV10).json_schema()
    for version, model in {
        "6": v6_ingest, "7": v7_ingest, "8": v8_ingest,
        "9": v9_ingest, "10": v10_ingest,
        "11": current_ingest, "12": current_ingest, "13": current_ingest,
    }.items():
        assert by_version[version]["cloud_ingest"] == model
    assert "LivenessAgent" not in by_version["13"]["cloud_liveness"]["$defs"]

    schema = by_version["14"]["cloud_liveness"]
    agent = schema["$defs"]["LivenessAgent"]
    assert set(agent["properties"]) == {
        "lane", "model", "turns", "last_event", "last_tool",
        "last_activity_at", "answer_hash",
    }
    assert "answer_hash" not in agent["required"]
    assert "agents" in schema["$defs"]["LivenessReconV14"]["properties"]
    snapshot = {
        "session_id": "sess_agents",
        "project_id": "local:project",
        "scope": "local",
        "display_name": "project",
        "run_started_at": None,
        "plans": [],
        "tasks": [],
        "jobs": [],
        "recons": [{
            "id": "rec_live", "query": "q", "agent_count": 1,
            "started_at": None,
            "agents": [{
                "lane": 0, "model": "m", "turns": 1,
                "last_event": "tool_turn", "last_tool": "read_file",
                "last_activity_at": "2026-12-29T00:00:00+00:00",
            }],
        }],
        "task_status_counts": {},
        "job_status_counts": {},
        "last_event": None,
        "last_activity_at": None,
        "snapshot_at": "2026-12-29T00:00:01+00:00",
    }
    validate(snapshot, schema)
    validate(snapshot, TypeAdapter(LivenessSnapshotV14).json_schema())


def test_v10_ingest_schema_declares_plan_graph_top_level_and_nested_shapes():
    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    ingest = publication["payloads_by_version"]["10"]["cloud_ingest"]
    defs = ingest["$defs"]
    event = defs["PlanGraphEvent"]
    assert event["properties"]["event_type"]["const"] == "plan_graph"
    branches = ingest["properties"]["events"]["items"].get(
        "oneOf", ingest["properties"]["events"]["items"].get("anyOf"),
    )
    assert "PlanGraphEvent" in {
        branch["$ref"].split("/")[-1] for branch in branches
    }

    data_schema = defs[event["properties"]["data"]["$ref"].split("/")[-1]]
    assert set(data_schema["properties"]) == {
        "graph_version", "plan_name", "intent_ref", "intent", "queue",
        "integration_branch", "truncated", "waves",
    }
    assert set(data_schema["required"]) == {"graph_version", "plan_name"}
    assert set(defs["PlanGraphWave"]["properties"]) == {
        "wave_id", "depends_on", "tasks",
    }
    assert set(defs["PlanGraphTask"]["properties"]) == {
        "task_ref", "title", "files", "status", "attempts",
        "job_id", "merge_sha", "coder", "validators",
    }
    assert set(defs["PlanGraphAttempt"]["properties"]) == {
        "started_at", "completed_at", "status", "halt_type",
    }
    assert set(defs["PlanGraphCoder"]["properties"]) == {"name", "model"}
    assert set(defs["PlanGraphValidator"]["properties"]) == {
        "id", "category", "model", "decided_by", "probability", "outcome",
    }


def test_cloud_schema_v15_declares_fast_report_and_answer():
    from pydantic import TypeAdapter

    from snodo.infrastructure.liveness_shapes_v15 import (
        LivenessAnswer,
        LivenessNowReport,
    )

    publication = json.loads(CliRunner().invoke(app, ["schema", "--json"]).stdout)
    payloads = publication["payloads"]
    by_version = publication["payloads_by_version"]
    v15 = by_version["15"]

    assert set(v15) == {
        "cloud_ingest", "cloud_liveness",
        "cloud_liveness_now", "cloud_liveness_answer",
    }
    assert v15["cloud_ingest"] == by_version["14"]["cloud_ingest"]
    assert v15["cloud_liveness"] == by_version["14"]["cloud_liveness"]
    assert payloads["cloud_liveness_now"] == v15["cloud_liveness_now"]
    assert payloads["cloud_liveness_answer"] == v15["cloud_liveness_answer"]
    assert v15["cloud_liveness_now"] == TypeAdapter(LivenessNowReport).json_schema()
    assert v15["cloud_liveness_answer"] == TypeAdapter(LivenessAnswer).json_schema()

    now_schema = v15["cloud_liveness_now"]
    assert set(now_schema["properties"]) == {
        "report", "session_id", "snapshot_at", "calls", "recons",
    }
    assert set(now_schema["required"]) == {
        "report", "session_id", "snapshot_at", "calls", "recons",
    }
    assert now_schema["properties"]["report"]["const"] == "now"
    assert now_schema["$defs"]["LivenessNowCall"]["required"] == [
        "id", "role", "model", "task_ref", "started_at",
    ]
    assert set(now_schema["$defs"]["LivenessNowRecon"]["properties"]) == {
        "id", "started_at", "agents",
    }
    assert set(now_schema["$defs"]["LivenessNowAgent"]["properties"]) == {
        "lane", "model",
    }

    answer_schema = v15["cloud_liveness_answer"]
    assert set(answer_schema["properties"]) == {"now", "every_seconds"}
    assert "required" not in answer_schema or answer_schema["required"] == []

    report = {
        "report": "now",
        "session_id": "sess_now",
        "snapshot_at": "2026-12-29T00:00:01+00:00",
        "calls": [
            {
                "id": "call_1", "role": "coder", "model": "m",
                "task_ref": "1.1", "started_at": "2026-12-29T00:00:00+00:00",
            },
            {
                "id": "call_2", "role": "validator:quality", "model": "m2",
                "task_ref": "1.1", "started_at": "2026-12-29T00:00:00+00:00",
            },
        ],
        "recons": [{
            "id": "rec_live",
            "started_at": "2026-12-29T00:00:00+00:00",
            "agents": [{"lane": 0, "model": "m"}],
        }],
    }
    validate(report, v15["cloud_liveness_now"])
    validate({**report, "calls": [], "recons": []}, v15["cloud_liveness_now"])

    without_report = {key: value for key, value in report.items() if key != "report"}
    with pytest.raises(ValidationError):
        validate(without_report, v15["cloud_liveness_now"])
    with pytest.raises(ValidationError):
        validate({**report, "report": "later"}, v15["cloud_liveness_now"])

    validate({}, v15["cloud_liveness_answer"])
    validate({"now": True, "every_seconds": 20}, v15["cloud_liveness_answer"])
    validate({"accepted": True, "now": True}, v15["cloud_liveness_answer"])
