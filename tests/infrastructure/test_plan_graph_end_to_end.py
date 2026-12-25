"""End-to-end pin for the plan graph path: files, builder, event, schema, lease.

One realistic temporary project exercises the real builder, emit helper,
version 10 batch contract, published schema, specification example and lease
projection together. The committed fixture records the exact graph shape for
the cloud team to reuse in their own tests.
"""

from __future__ import annotations

import importlib.util
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml
from jsonschema import validate
from typer.testing import CliRunner

from snodo.cli.commands.cloud_cmd import app as cloud_app
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.cloud_sync import (
    AuditIngestBatchV10,
    _payload_for_events,
    _v5_payload,
)
from snodo.infrastructure.plan_graph import build_plan_graph
from snodo.infrastructure.plan_graph_emit import emit_plan_graph

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "plan_graph_sample.json"
SPEC_PATH = REPO_ROOT / "docs" / "specs" / "plan-graph.md"

PLAN_NAME = "plan-graph-sample"
QUEUE = "plan-queue"
INTENT_REF = "int_4f2a9c"
INTENT_TEXT = "Show every plan as a graph in the cloud app."
INTEGRATION_BRANCH = "plan/plan-graph-sample/integration"
MERGE_SHA = "0123456789abcdef0123456789abcdef01234567"
JOB_ID = "job_plan_graph_1"
CODER_NAME = "opencode"
CODER_MODEL = "openai/gpt-5"

TASK_BUILDER = "1.1_builder"
TASK_EMIT = "1.2_emit"
TASK_SCHEMA = "2.1_schema"


class Project(NamedTuple):
    root: Path
    audit_log: AuditLog


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_project(root: Path) -> AuditLog:
    plan_dir = root / ".snodo" / "plans" / PLAN_NAME
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "plan.yml").write_text(
        yaml.safe_dump(
            {
                "name": PLAN_NAME,
                "intent": INTENT_TEXT,
                "intent_ref": INTENT_REF,
                "waves": [
                    {
                        "id": 1,
                        "depends_on": [],
                        "tasks": [TASK_BUILDER, TASK_EMIT],
                    },
                    {
                        "id": 2,
                        "depends_on": [1],
                        "tasks": [TASK_SCHEMA],
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    _write_json(
        plan_dir / "status.json",
        {
            "tasks": {
                TASK_BUILDER: {"status": "completed"},
                TASK_EMIT: {"status": "completed"},
                TASK_SCHEMA: {"status": "pending"},
            },
            "integration": {"branch": INTEGRATION_BRANCH},
        },
    )

    _write_text(
        plan_dir / "wave_1" / f"{TASK_BUILDER}_task.md",
        "Files that may change (create the new ones): "
        "`packages/snodo-foundation/src/snodo/infrastructure/plan_graph.py`, "
        "`tests/infrastructure/test_plan_graph.py`\n\n"
        "INTENT\n"
        "Build the plan graph from the plan files on disk.\n\n"
        "EVIDENCE\nThe builder reads plans, specs, statuses and attempts.\n",
    )
    _write_text(
        plan_dir / "wave_1" / f"{TASK_EMIT}_task.md",
        "Files that may change: "
        "`packages/snodo-foundation/src/snodo/infrastructure/plan_graph_emit.py`, "
        "`scripts/cloud_payload_schema.py`\n\n"
        "INTENT\n"
        "Emit the plan graph event once per change.\n\n"
        "EVIDENCE\nThe helper deduplicates by content digest.\n",
    )
    _write_text(
        plan_dir / "wave_2" / f"{TASK_SCHEMA}_task.md",
        "Files that may change: "
        "`packages/snodo-foundation/src/snodo/infrastructure/cloud_interface.py`\n\n"
        "INTENT\n"
        "Publish the version 10 schema and hold older leases.\n",
    )

    attempts = root / ".snodo" / "tasks" / TASK_EMIT / "attempts"
    _write_json(
        attempts / "01.json",
        {
            "started_at": "2026-12-24T11:20:00+00:00",
            "completed_at": "2026-12-24T11:30:00+00:00",
            "status": "halted",
            "halt": {"halt_type": "validator_blocker"},
        },
    )
    _write_json(
        attempts / "02.json",
        {
            "started_at": "2026-12-24T11:40:00+00:00",
            "completed_at": "2026-12-24T11:55:00+00:00",
            "status": "completed",
            "halt": None,
        },
    )

    _write_text(
        root / ".snodo" / "protocol.yml",
        yaml.safe_dump(
            {
                "validators": [
                    {"validator_id": "security", "validator_type": "security"},
                    {"validator_id": "quality", "validator_type": "quality"},
                ],
            },
            sort_keys=False,
        ),
    )

    job_dir = root / ".snodo" / "jobs" / JOB_ID
    _write_json(
        job_dir / "task.json",
        {"task_id": TASK_BUILDER, "task_plan": PLAN_NAME},
    )
    _write_json(
        job_dir / "state.json",
        {
            "usage": [
                {
                    "role": "validator:security",
                    "model": "openai/gpt-5-mini",
                    "served_model": "openai/gpt-5-mini",
                    "timestamp": "2026-12-24T11:02:00+00:00",
                },
                {
                    "role": "validator:quality",
                    "model": "anthropic/claude-sonnet-4",
                    "served_model": "anthropic/claude-sonnet-4",
                    "timestamp": "2026-12-24T11:03:00+00:00",
                },
            ],
        },
    )
    _write_text(
        job_dir / "stdout.log",
        "    security: model selected openai/gpt-5-mini (decided_by=jev, p=0.82)\n"
        "    quality: model selected anthropic/claude-sonnet-4 (decided_by=default)\n",
    )

    audit_log = AuditLog(
        str(root / ".snodo" / "audit.log"),
        project_id="local:plan-graph-sample",
    )
    audit_log.append_event(
        "dispatch",
        {
            "task_ref": TASK_BUILDER,
            "plan_name": PLAN_NAME,
            "coder": CODER_NAME,
            "coder_model": CODER_MODEL,
        },
    )
    audit_log.append_event(
        "validate",
        {
            "task_ref": TASK_BUILDER,
            "plan_name": PLAN_NAME,
            "phase": "post_execute",
            "results": [
                {"validator_id": "security", "severity": "pass"},
                {"validator_id": "quality", "severity": "warn"},
            ],
        },
    )
    audit_log.append_event(
        "task_merged",
        {
            "task_ref": TASK_BUILDER,
            "plan_name": PLAN_NAME,
            "merge_sha": MERGE_SHA,
        },
    )
    return audit_log


def _enable_cloud_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "snodo-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yml").write_text(
        yaml.safe_dump(
            {
                "cloud": {
                    "sync_enabled": True,
                    "api_key": "test-only-plan-graph-key",
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SNODO_HOME", str(home))


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    root = tmp_path / "project"
    audit_log = _seed_project(root)
    _enable_cloud_sync(tmp_path, monkeypatch)
    return Project(root=root, audit_log=audit_log)


def _plan_graph_event(audit_log: AuditLog):
    events = [event for event in audit_log.events if event.event_type == "plan_graph"]
    assert len(events) == 1
    return events[0]


def _wire_event(
    sequence: int,
    event_type: str,
    data: dict,
    *,
    timestamp: str = "2026-12-24T12:00:00+00:00",
) -> dict:
    return {
        "sequence": sequence,
        "timestamp": timestamp,
        "event_type": event_type,
        "project_id": "local:plan-graph-sample",
        "scope": "local",
        "data": data,
        "previous_hash": "0" * 64 if sequence == 1 else "1" * 64,
        "event_hash": "2" * 64,
    }


def _wire_payload(*events: dict) -> dict:
    return {
        "session_id": "sess_plan_graph_e2e",
        "project_path": "/work/plan-graph-sample",
        "display_name": "plan-graph-sample",
        "events": list(events),
    }


@lru_cache(maxsize=1)
def _cli_published_v10_schema() -> dict:
    result = CliRunner().invoke(cloud_app, ["schema", "--json"])
    assert result.exit_code == 0, result.output
    publication = json.loads(result.stdout)
    return publication["payloads_by_version"]["10"]["cloud_ingest"]


@lru_cache(maxsize=1)
def _script_published_v10_schema() -> dict:
    script = REPO_ROOT / "scripts" / "cloud_payload_schema.py"
    spec = importlib.util.spec_from_file_location("cloud_payload_schema_e2e", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.published_schemas()["cloud_ingest_v10"]


def test_builds_expected_graph_from_realistic_project(project):
    graph = build_plan_graph(project.root, PLAN_NAME, queue=QUEUE)

    assert graph is not None
    assert set(graph) == {
        "graph_version",
        "plan_name",
        "intent_ref",
        "intent",
        "queue",
        "integration_branch",
        "waves",
    }
    assert "truncated" not in graph
    assert graph["graph_version"] == 1
    assert graph["plan_name"] == PLAN_NAME
    assert graph["intent_ref"] == INTENT_REF
    assert graph["intent"] == INTENT_TEXT
    assert graph["queue"] == QUEUE
    assert graph["integration_branch"] == INTEGRATION_BRANCH

    assert [(wave["wave_id"], wave["depends_on"]) for wave in graph["waves"]] == [
        ("1", []),
        ("2", ["1"]),
    ]
    assert all(
        set(wave) == {"wave_id", "depends_on", "tasks"} for wave in graph["waves"]
    )
    assert [
        [task["task_ref"] for task in wave["tasks"]] for wave in graph["waves"]
    ] == [
        [TASK_BUILDER, TASK_EMIT],
        [TASK_SCHEMA],
    ]

    builder, emitter = graph["waves"][0]["tasks"]
    schema = graph["waves"][1]["tasks"][0]
    task_keys = {
        "task_ref",
        "title",
        "files",
        "status",
        "attempts",
        "job_id",
        "merge_sha",
        "coder",
        "validators",
    }
    assert set(builder) == task_keys
    assert set(emitter) == task_keys
    assert set(schema) == task_keys

    assert builder["title"] == "Build the plan graph from the plan files on disk."
    assert builder["files"] == [
        "packages/snodo-foundation/src/snodo/infrastructure/plan_graph.py",
        "tests/infrastructure/test_plan_graph.py",
    ]
    assert builder["status"] == "completed"
    assert builder["attempts"] == []
    assert builder["job_id"] == JOB_ID
    assert builder["merge_sha"] == MERGE_SHA
    assert builder["coder"] == {"name": CODER_NAME, "model": CODER_MODEL}
    assert [validator["id"] for validator in builder["validators"]] == [
        "quality",
        "security",
    ]
    assert all(
        set(validator)
        == {
            "id",
            "category",
            "model",
            "decided_by",
            "probability",
            "outcome",
        }
        for validator in builder["validators"]
    )
    by_id = {validator["id"]: validator for validator in builder["validators"]}
    assert by_id["security"] == {
        "id": "security",
        "category": "security",
        "model": "openai/gpt-5-mini",
        "decided_by": "jev",
        "probability": 0.82,
        "outcome": "pass",
    }
    assert by_id["quality"] == {
        "id": "quality",
        "category": "quality",
        "model": "anthropic/claude-sonnet-4",
        "decided_by": "default",
        "probability": None,
        "outcome": "warn",
    }

    assert emitter["title"] == "Emit the plan graph event once per change."
    assert emitter["files"] == [
        "packages/snodo-foundation/src/snodo/infrastructure/plan_graph_emit.py",
        "scripts/cloud_payload_schema.py",
    ]
    assert emitter["status"] == "completed"
    assert emitter["job_id"] is None
    assert emitter["merge_sha"] is None
    assert emitter["coder"] is None
    assert emitter["validators"] == []
    assert [attempt["status"] for attempt in emitter["attempts"]] == [
        "halted",
        "completed",
    ]
    assert all(
        set(attempt) == {"started_at", "completed_at", "status", "halt_type"}
        for attempt in emitter["attempts"]
    )
    assert emitter["attempts"][0]["halt_type"] == "validator_blocker"
    assert emitter["attempts"][-1]["halt_type"] is None
    assert emitter["attempts"][0]["started_at"] < emitter["attempts"][-1]["started_at"]

    assert schema["title"] == "Publish the version 10 schema and hold older leases."
    assert schema["files"] == [
        "packages/snodo-foundation/src/snodo/infrastructure/cloud_interface.py",
    ]
    assert schema["status"] == "pending"
    assert schema["attempts"] == []
    assert schema["job_id"] is None
    assert schema["merge_sha"] is None
    assert schema["coder"] is None
    assert schema["validators"] == []


def test_emits_once_and_dedupes_second_call(project):
    audit_log = project.audit_log
    assert [e for e in audit_log.events if e.event_type == "plan_graph"] == []

    assert emit_plan_graph(audit_log, project.root, PLAN_NAME, queue=QUEUE) is True
    first = _plan_graph_event(audit_log)
    assert first.data == build_plan_graph(project.root, PLAN_NAME, queue=QUEUE)

    assert emit_plan_graph(audit_log, project.root, PLAN_NAME, queue=QUEUE) is False
    assert len([e for e in audit_log.events if e.event_type == "plan_graph"]) == 1


def test_event_validates_against_version_10_batch_model_and_published_schema(project):
    audit_log = project.audit_log
    assert emit_plan_graph(audit_log, project.root, PLAN_NAME, queue=QUEUE) is True
    event = _plan_graph_event(audit_log)
    payload = _payload_for_events(
        "sess_plan_graph_e2e",
        "/work/plan-graph-sample",
        [event],
    )

    batch = AuditIngestBatchV10.model_validate(payload)
    assert batch.events[0].event_type == "plan_graph"
    assert batch.events[0].data.plan_name == PLAN_NAME

    cli_schema = _cli_published_v10_schema()
    script_schema = _script_published_v10_schema()
    assert script_schema == cli_schema
    validate(payload, cli_schema)
    validate(payload, script_schema)


def test_specification_example_validates_against_version_10_batch_model():
    text = SPEC_PATH.read_text(encoding="utf-8")
    match = re.search(r"```json\s*\n(.*?)\n```", text, re.DOTALL)
    assert match is not None
    example = json.loads(match.group(1))
    payload = _wire_payload(_wire_event(1, "plan_graph", example))

    batch = AuditIngestBatchV10.model_validate(payload)
    assert batch.events[0].event_type == "plan_graph"
    assert batch.events[0].data.plan_name == example["plan_name"]


def test_lease_9_holds_plan_graph_and_suffix_while_lease_10_passes(project):
    audit_log = project.audit_log
    assert emit_plan_graph(audit_log, project.root, PLAN_NAME, queue=QUEUE) is True
    audit_log.append_event(
        "transition",
        {"from_mode": "running", "to_mode": "idle"},
    )
    payload = _payload_for_events(
        "sess_plan_graph_e2e",
        "/work/plan-graph-sample",
        audit_log.events,
    )
    graph_index = next(
        index
        for index, event in enumerate(payload["events"])
        if event["event_type"] == "plan_graph"
    )
    assert [e["event_type"] for e in payload["events"][graph_index:]] == [
        "plan_graph",
        "transition",
    ]

    lease_9 = CloudLease(
        "lease-plan-graph-9",
        "opaque-token",
        9_999_999_999.0,
        interface_version=9,
    )
    lease_10 = CloudLease(
        "lease-plan-graph-10",
        "opaque-token",
        9_999_999_999.0,
        interface_version=10,
    )

    projected_9 = _v5_payload(payload, lease_9.interface_version)
    assert projected_9 == {
        **payload,
        "events": payload["events"][:graph_index],
    }
    assert [e["event_type"] for e in projected_9["events"]] == [
        "dispatch",
        "validate",
        "task_merged",
    ]

    projected_10 = _v5_payload(payload, lease_10.interface_version)
    assert projected_10 is payload
    assert [e["event_type"] for e in projected_10["events"]] == [
        "dispatch",
        "validate",
        "task_merged",
        "plan_graph",
        "transition",
    ]

    leading_graph = {**payload, "events": payload["events"][graph_index:]}
    assert _v5_payload(leading_graph, lease_9.interface_version) is None


def test_fresh_graph_equals_committed_sample(project):
    raw = FIXTURE_PATH.read_text(encoding="utf-8")
    sample = json.loads(raw)
    graph = build_plan_graph(project.root, PLAN_NAME, queue=QUEUE)

    assert graph == sample
    assert raw == json.dumps(sample, indent=2, sort_keys=True) + "\n"
