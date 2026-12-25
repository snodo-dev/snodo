"""End-to-end pin for the plan detail path: files, builder, emit, envelope.

One realistic temporary project exercises the real builder, payload envelope,
secret redaction, size guard and emitter against plan folders, task specs,
job state and logs, and the project audit log. The committed fixture records
the exact emitted event data for the cloud side to reuse.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

from snodo.infrastructure import cloud_lease, cloud_sync
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.plan_detail import build_plan_detail
from snodo.infrastructure.plan_detail_emit import emit_plan_detail
from snodo.infrastructure.plan_detail_payload import MAX_PAYLOAD_BYTES

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "plan_detail_sample.json"

PLAN_NAME = "plan-detail-sample"
PROJECT_ID = "local:plan-detail-sample"
INTENT_REF = "int_7c3b1d"
INTENT_TEXT = "Show the live plan detail in the cloud app."
INTEGRATION_BRANCH = "plan/plan-detail-sample/integration"
MERGE_SHA = "0123456789abcdef0123456789abcdef01234567"
CODER_MODEL = "openai/gpt-5"

TASK_CONTRACT = "1.1_contract"
TASK_PAYLOAD = "1.2_payload"
TASK_EMIT = "2.1_emit"

SPEC_MARKER = "SPEC-MARKER-9d7c: keep this authored sentence out of the cloud event."
SECRET_TOKEN = "sndo_live_47f1c9be82ad"

JOB_CONTRACT = "job_plan_detail_1"
JOB_PAYLOAD = "job_plan_detail_2"
JOB_EMIT = "job_plan_detail_3"


class Project(NamedTuple):
    root: Path
    audit_log: AuditLog


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _signed_audit_event(
    sequence: int,
    timestamp: str,
    event_type: str,
    data: dict,
    previous_hash: str,
) -> dict:
    event = {
        "sequence": sequence,
        "timestamp": timestamp,
        "event_type": event_type,
        "project_id": PROJECT_ID,
        "data": data,
        "previous_hash": previous_hash,
    }
    signed = {
        key: event[key]
        for key in (
            "sequence",
            "timestamp",
            "event_type",
            "project_id",
            "data",
            "previous_hash",
        )
    }
    event["event_hash"] = hashlib.sha256(
        json.dumps(signed, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return event


def _append_audit_events(
    path: Path,
    entries: list[tuple[str, str, dict]],
    *,
    sequence: int = 0,
    previous_hash: str = "0" * 64,
) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for timestamp, event_type, data in entries:
            event = _signed_audit_event(
                sequence, timestamp, event_type, data, previous_hash
            )
            stream.write(json.dumps(event) + "\n")
            sequence += 1
            previous_hash = event["event_hash"]
    return sequence, previous_hash


def _seed_job(
    root: Path,
    job_id: str,
    task_id: str,
    usage: list[dict],
    stdout_lines: list[str],
) -> None:
    job_dir = root / ".snodo" / "jobs" / job_id
    _write_json(
        job_dir / "task.json",
        {"task_id": task_id, "task_plan": PLAN_NAME},
    )
    _write_json(job_dir / "state.json", {"usage": usage})
    _write_text(
        job_dir / "stdout.log",
        "".join(line + "\n" for line in stdout_lines)
        + f"    artifact path {root}/src/{task_id}.py token {SECRET_TOKEN}\n",
    )


def _seed_project(root: Path) -> AuditLog:
    plan_dir = root / ".snodo" / "plans" / PLAN_NAME
    plan_dir.mkdir(parents=True, exist_ok=True)
    _write_text(
        plan_dir / "plan.yml",
        yaml.safe_dump(
            {
                "name": PLAN_NAME,
                "intent": INTENT_TEXT,
                "intent_ref": INTENT_REF,
                "waves": [
                    {
                        "id": 1,
                        "depends_on": [],
                        "tasks": [TASK_CONTRACT, TASK_PAYLOAD],
                    },
                    {
                        "id": 2,
                        "depends_on": [1],
                        "tasks": [TASK_EMIT],
                    },
                ],
            },
            sort_keys=False,
        ),
    )
    _write_json(
        plan_dir / "status.json",
        {
            "tasks": {
                TASK_CONTRACT: {"status": "completed"},
                TASK_PAYLOAD: {"status": "completed"},
                TASK_EMIT: {"status": "pending"},
            },
            "integration": {
                "branch": INTEGRATION_BRANCH,
                "base_branch": "main",
                "base_sha": None,
            },
        },
    )

    for wave, task in ((1, TASK_CONTRACT), (1, TASK_PAYLOAD), (2, TASK_EMIT)):
        _write_text(
            plan_dir / f"wave_{wave}" / f"{task}_task.md",
            f"Files that may change: `src/{task}.py`\n\n"
            f"INTENT\n{SPEC_MARKER}\n\n"
            "EVIDENCE\nThe test reads only compact audit and usage data.\n",
        )

    _write_json(
        root / ".snodo" / "intents" / INTENT_REF / "intent.json",
        {
            "id": INTENT_REF,
            "text": INTENT_TEXT,
            "created_at": "2026-12-24T10:50:00+00:00",
            "issue": None,
            "supersedes": None,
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

    _seed_job(
        root,
        JOB_CONTRACT,
        TASK_CONTRACT,
        [
            {
                "role": "coder",
                "model": CODER_MODEL,
                "served_model": CODER_MODEL,
                "timestamp": "2026-12-24T11:02:00+00:00",
                "input_tokens": 1200,
                "output_tokens": 300,
                "duration_ms": 42000,
            },
            {
                "role": "validator:security",
                "model": "openai/gpt-5-mini",
                "served_model": "openai/gpt-5-mini",
                "timestamp": "2026-12-24T11:03:00+00:00",
                "input_tokens": 500,
                "output_tokens": 80,
                "duration_ms": 9000,
            },
            {
                "role": "validator:quality",
                "model": "anthropic/claude-sonnet-4",
                "served_model": "anthropic/claude-sonnet-4",
                "timestamp": "2026-12-24T11:04:00+00:00",
                "input_tokens": 400,
                "output_tokens": 60,
                "duration_ms": 8000,
            },
        ],
        [
            "    security: model selected openai/gpt-5-mini (decided_by=jev, p=0.82)",
            "    quality: model selected anthropic/claude-sonnet-4 (decided_by=default)",
        ],
    )
    _seed_job(
        root,
        JOB_PAYLOAD,
        TASK_PAYLOAD,
        [
            {
                "role": "coder",
                "model": CODER_MODEL,
                "served_model": CODER_MODEL,
                "timestamp": "2026-12-24T11:10:00+00:00",
                "input_tokens": 1000,
                "output_tokens": 250,
                "duration_ms": 30000,
            },
            {
                "role": "validator:security",
                "model": "openai/gpt-5-mini",
                "served_model": "openai/gpt-5-mini",
                "timestamp": "2026-12-24T11:11:00+00:00",
                "input_tokens": 300,
                "output_tokens": 50,
                "duration_ms": 5000,
            },
        ],
        ["    security: model selected openai/gpt-5-mini (decided_by=default)"],
    )
    _seed_job(
        root,
        JOB_EMIT,
        TASK_EMIT,
        [
            {
                "role": "coder",
                "model": CODER_MODEL,
                "served_model": CODER_MODEL,
                "timestamp": "2026-12-24T11:25:00+00:00",
                "input_tokens": 600,
                "output_tokens": 100,
                "duration_ms": 12000,
            },
        ],
        [],
    )

    audit_path = root / ".snodo" / "audit.log"
    _append_audit_events(
        audit_path,
        [
            (
                "2026-12-24T11:00:00+00:00",
                "plan_run",
                {"plan_name": PLAN_NAME, "phase": "start"},
            ),
            (
                "2026-12-24T11:05:00+00:00",
                "dispatch",
                {
                    "plan_name": PLAN_NAME,
                    "task_ref": TASK_CONTRACT,
                    "coder": "opencode",
                    "coder_model": CODER_MODEL,
                    "branch": f"task/{TASK_CONTRACT}",
                },
            ),
            (
                "2026-12-24T11:20:00+00:00",
                "validate",
                {
                    "plan_name": PLAN_NAME,
                    "task_ref": TASK_CONTRACT,
                    "phase": "post_execute",
                    "outcome": "pass",
                    "validators_invoked": ["security", "quality"],
                },
            ),
            (
                "2026-12-24T11:30:00+00:00",
                "task_merged",
                {
                    "plan_name": PLAN_NAME,
                    "task_ref": TASK_CONTRACT,
                    "branch": f"task/{TASK_CONTRACT}",
                    "merge_sha": MERGE_SHA,
                    "files_changed": 3,
                    "insertions": 120,
                    "deletions": 4,
                },
            ),
        ],
    )
    return AuditLog(str(audit_path), project_id=PROJECT_ID)


def _enable_cloud(monkeypatch: pytest.MonkeyPatch, interface_version: int = 11) -> None:
    monkeypatch.setattr(cloud_sync, "_should_sync", lambda config=None: True)
    lease = CloudLease(
        jti="jti",
        token="tok",
        expires_at=9e12,
        interface_version=interface_version,
    )
    monkeypatch.setattr(
        cloud_lease, "get_current_lease", lambda session_id=None: lease
    )


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    root = tmp_path / "project"
    audit_log = _seed_project(root)
    _enable_cloud(monkeypatch)
    return Project(root=root, audit_log=audit_log)


def _plan_detail_events(audit_log: AuditLog) -> list:
    return [event for event in audit_log.events if event.event_type == "plan_detail"]


def _plan_detail_event(audit_log: AuditLog):
    events = _plan_detail_events(audit_log)
    assert len(events) == 1
    return events[0]


def test_emits_real_plan_detail_with_privacy_size_and_plan_shape(project, tmp_path):
    assert emit_plan_detail(project.audit_log, project.root, PLAN_NAME) is True
    event = _plan_detail_event(project.audit_log)
    data = event.data

    assert data["detail_version"] == 1
    assert data["plan_name"] == PLAN_NAME
    assert data["intent_ref"] == INTENT_REF
    detail = data["detail"]
    assert "now" not in detail

    serialized = json.dumps(
        data, separators=(",", ":"), ensure_ascii=False, default=str
    )
    assert len(serialized.encode("utf-8")) <= MAX_PAYLOAD_BYTES
    assert SPEC_MARKER not in serialized
    assert SECRET_TOKEN not in serialized
    assert str(project.root) not in serialized
    assert str(tmp_path) not in serialized

    assert detail["waves"] == [
        {"id": 1, "depends_on": [], "tasks": [TASK_CONTRACT, TASK_PAYLOAD]},
        {"id": 2, "depends_on": [1], "tasks": [TASK_EMIT]},
    ]
    assert set(detail["tasks"]) == {TASK_CONTRACT, TASK_PAYLOAD, TASK_EMIT}
    assert detail["tasks"][TASK_CONTRACT]["status"] == "completed"
    assert detail["tasks"][TASK_PAYLOAD]["status"] == "completed"
    assert detail["tasks"][TASK_EMIT]["status"] == "pending"
    for task, wave in (
        (TASK_CONTRACT, 1),
        (TASK_PAYLOAD, 1),
        (TASK_EMIT, 2),
    ):
        assert detail["tasks"][task]["wave"] == wave

    assert any(
        event_item["type"] == "task_merged"
        and event_item["task"] == TASK_CONTRACT
        and event_item["merge_sha"] == MERGE_SHA
        for event_item in detail["events"]
    )


def test_second_emit_with_unchanged_files_appends_nothing_then_status_change_emits(project):
    audit_log = project.audit_log
    assert emit_plan_detail(audit_log, project.root, PLAN_NAME) is True
    assert emit_plan_detail(audit_log, project.root, PLAN_NAME) is False
    assert len(_plan_detail_events(audit_log)) == 1

    status_path = project.root / ".snodo" / "plans" / PLAN_NAME / "status.json"
    status_data = json.loads(status_path.read_text(encoding="utf-8"))
    status_data["tasks"][TASK_EMIT]["status"] = "in_progress"
    _write_json(status_path, status_data)

    assert emit_plan_detail(audit_log, project.root, PLAN_NAME) is True
    events = _plan_detail_events(audit_log)
    assert len(events) == 2
    assert events[-1].data["detail"]["tasks"][TASK_EMIT]["status"] == "in_progress"


def test_lease_interface_10_appends_nothing(tmp_path, monkeypatch):
    root = tmp_path / "project"
    audit_log = _seed_project(root)
    _enable_cloud(monkeypatch, interface_version=10)

    assert emit_plan_detail(audit_log, root, PLAN_NAME) is False
    assert _plan_detail_events(audit_log) == []
    assert not (root / ".snodo" / "plan_detail_digests.json").exists()


def test_builder_detail_keeps_now_local_only(project):
    detail = build_plan_detail(project.root, PLAN_NAME)
    assert detail is not None
    assert detail["now"] == {}

    assert emit_plan_detail(project.audit_log, project.root, PLAN_NAME) is True
    data = _plan_detail_event(project.audit_log).data
    assert "now" not in data["detail"]


def test_three_thousand_synthetic_events_truncate_within_cap(tmp_path, monkeypatch):
    root = tmp_path / "project"
    audit_log = _seed_project(root)

    audit_path = root / ".snodo" / "audit.log"
    sequence = len(audit_log.events)
    previous_hash = audit_log.events[-1].event_hash
    synthetic: list[tuple[str, str, dict]] = []
    validators = [f"validator_{index:02d}_longname" for index in range(8)]
    for _ in range(3000):
        synthetic.append(
            (
                "2026-12-24T11:57:00+00:00",
                "validate",
                {
                    "plan_name": PLAN_NAME,
                    "task_ref": TASK_CONTRACT,
                    "phase": "post_execute",
                    "outcome": "pass",
                    "validators_invoked": validators,
                },
            )
        )
    synthetic.append(
        (
            "2026-12-24T12:00:00+00:00",
            "plan_run",
            {"plan_name": PLAN_NAME, "phase": "complete"},
        )
    )
    _append_audit_events(
        audit_path,
        synthetic,
        sequence=sequence,
        previous_hash=previous_hash,
    )
    audit_log = AuditLog(str(audit_path), project_id=PROJECT_ID)
    _enable_cloud(monkeypatch)

    assert emit_plan_detail(audit_log, root, PLAN_NAME) is True
    event = _plan_detail_event(audit_log)
    data = event.data

    assert data["truncated"] is True
    assert len(data["detail"]["events"]) == 500
    serialized = json.dumps(
        data, separators=(",", ":"), ensure_ascii=False, default=str
    )
    assert len(serialized.encode("utf-8")) <= MAX_PAYLOAD_BYTES


def test_fresh_detail_equals_committed_sample(project):
    raw = FIXTURE_PATH.read_text(encoding="utf-8")
    sample = json.loads(raw)
    assert set(sample) == {"detail_version", "plan_name", "intent_ref", "detail"}

    assert emit_plan_detail(project.audit_log, project.root, PLAN_NAME) is True
    event = _plan_detail_event(project.audit_log)

    assert event.data == sample
    assert raw == json.dumps(sample, indent=2, sort_keys=True) + "\n"
