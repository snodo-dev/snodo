"""Tests for compact session decision audit summaries."""

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from snodo.infrastructure.decision_audit import (
    canonical_digest,
    summarize_halt_entry,
    summarize_task_failure_entry,
)
from snodo.infrastructure.session import SessionManager


def _seed_project(path: Path, project_id: str) -> str:
    path.mkdir(parents=True, exist_ok=True)
    snodo_dir = path / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "project.json").write_text(json.dumps({
        "id": project_id,
        "project.id": project_id,
        "scope": "remote",
    }))
    return str(path)


@pytest.fixture
def sessions_dir(tmp_path):
    directory = tmp_path / "sessions"
    directory.mkdir()
    return directory


@pytest.fixture
def project_root(tmp_path):
    return _seed_project(tmp_path / "project", "github.com/test/decision-audit")


@pytest.fixture
def audit_log():
    return MagicMock()


@pytest.fixture
def mgr(sessions_dir, audit_log):
    return SessionManager(audit_log=audit_log, sessions_dir=sessions_dir)


def _decision_events(audit_log):
    return [
        call.args[1]
        for call in audit_log.append_event.call_args_list
        if call.args[0] == "session_decision_updated"
    ]


def _digest(entry):
    canonical = json.dumps(
        entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _halt_entry():
    return {
        "status": "blocked",
        "halt_type": "blocker",
        "raw_halt_type": "blocker",
        "reason": "first line\nsecond line " * 30,
        "task_id": "task-1",
        "task_spec": "SECRET TASK SPEC should not be audited",
        "validator_results": [
            {
                "validator_id": "quality",
                "severity": "blocker",
                "justification": "SECRET JUSTIFICATION should not be audited",
            },
            {
                "validator_id": "architecture",
                "severity": "pass",
                "justification": "looks fine",
            },
            {
                "validator_id": "security",
                "severity": None,
                "justification": "could not decide",
                "error": False,
            },
            {
                "validator_id": "failing-judge",
                "severity": None,
                "error": True,
            },
        ],
        "attempts": [{"attempt": 1, "outcome": "blocked"}],
        "pre_validation": {"outcome": "pass"},
        "post_validation": {"outcome": "blocked"},
        "phase": "post_execute",
    }


def test_halt_update_keeps_full_checkpoint_and_audits_summary(
    mgr, audit_log, project_root,
):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()
    entry = _halt_entry()

    mgr.update_decision(session.session_id, "halt", {"task-1": entry})

    checkpoint_entry = mgr.load_session(session.session_id).checkpoint.decisions[
        "halt"
    ]["task-1"]
    assert checkpoint_entry == entry

    events = _decision_events(audit_log)
    assert len(events) == 1
    value = events[0]["value"]
    assert list(value) == ["task-1"]
    summary = value["task-1"]
    assert set(summary) == {
        "task_ref", "status", "halt_type", "raw_halt_type", "phase", "reason",
        "blocker_validators", "abstained_validators", "validators", "sha256",
    }
    assert summary["task_ref"] == "task-1"
    assert summary["status"] == "blocked"
    assert summary["halt_type"] == "blocker"
    assert summary["raw_halt_type"] == "blocker"
    assert summary["phase"] == "post_execute"
    assert "\n" not in summary["reason"]
    assert len(summary["reason"]) <= 200
    assert summary["blocker_validators"] == ["quality"]
    assert summary["abstained_validators"] == ["security"]
    assert summary["validators"] == [
        {"validator_id": "quality", "severity": "blocker"},
        {"validator_id": "architecture", "severity": "pass"},
        {"validator_id": "security", "severity": None},
        {"validator_id": "failing-judge", "severity": None},
    ]
    assert "SECRET TASK SPEC" not in json.dumps(value)
    assert "SECRET JUSTIFICATION" not in json.dumps(value)
    assert "justification" not in json.dumps(value)

    assert summary["sha256"] == _digest(checkpoint_entry)
    assert summary["sha256"] == canonical_digest(entry)


def test_task_failure_update_audits_no_spec_text(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()
    entry = {
        "spec": "SECRET CURRENT SPEC",
        "original_spec": "SECRET ORIGINAL SPEC",
        "superseded_specs": ["SECRET SUPERSEDED SPEC"],
        "superseded_spec": "SECRET SUPERSEDED SPEC",
        "branch": "task/t1",
        "attempt": 2,
        "phase": "post_execute",
        "timestamp": "2026-12-28T10:00:00+00:00",
        "failed_validators": [{
            "validator_id": "quality",
            "severity": "blocker",
            "justification": "SECRET JUSTIFICATION",
        }],
        "files_changed": ["src/app.py"],
    }

    mgr.update_decision(session.session_id, "task_failure", {"t1": entry})

    checkpoint_entry = mgr.load_session(
        session.session_id,
    ).checkpoint.decisions["task_failure"]["t1"]
    assert checkpoint_entry == entry

    events = _decision_events(audit_log)
    assert len(events) == 1
    summary = events[0]["value"]["t1"]
    assert set(summary) == {
        "task_ref", "attempt", "branch", "phase", "timestamp",
        "validators", "sha256",
    }
    assert summary["task_ref"] == "t1"
    assert summary["attempt"] == 2
    assert summary["branch"] == "task/t1"
    assert summary["phase"] == "post_execute"
    assert summary["timestamp"] == "2026-12-28T10:00:00+00:00"
    assert summary["validators"] == [{
        "validator_id": "quality", "severity": "blocker",
    }]
    serialized = json.dumps(events[0]["value"])
    assert "SECRET" not in serialized
    assert "justification" not in serialized
    assert summary["sha256"] == _digest(checkpoint_entry)


def test_classification_changes_checkpoint_and_writes_no_event(
    mgr, audit_log, project_root,
):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()

    value = {"t1": {"flow_type": "feature", "wave_id": "w1", "task_spec": "spec"}}
    mgr.update_decision(session.session_id, "classification", value)

    loaded = mgr.load_session(session.session_id)
    assert loaded.checkpoint.decisions["classification"] == value
    assert _decision_events(audit_log) == []


def test_unchanged_value_writes_no_event_for_any_key(
    mgr, audit_log, project_root,
):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()

    mgr.update_decision(session.session_id, "auto_approve", True)
    mgr.update_decision(session.session_id, "auto_approve", True)
    assert len(_decision_events(audit_log)) == 1

    audit_log.reset_mock()
    pending = {"t1": {"type": "adjudicate", "severity": "warn"}}
    mgr.update_decision(session.session_id, "pending_decisions", pending)
    mgr.update_decision(
        session.session_id,
        "pending_decisions",
        {"t1": {"type": "adjudicate", "severity": "warn"}},
    )
    assert len(_decision_events(audit_log)) == 1

    audit_log.reset_mock()
    mgr.update_decision(
        session.session_id, "halt", {"t1": {"status": "blocked"}},
    )
    mgr.update_decision(
        session.session_id, "halt", {"t1": {"status": "blocked"}},
    )
    assert len(_decision_events(audit_log)) == 1


def test_removed_entry_still_writes_event_with_changed_entries(
    mgr, audit_log, project_root,
):
    session = mgr.create_session("producer", project_root)
    mgr.update_decision(
        session.session_id, "halt", {
            "t1": {"status": "blocked", "task_id": "t1"},
            "t2": {"status": "blocked", "task_id": "t2"},
        },
    )
    audit_log.reset_mock()

    mgr.update_decision(
        session.session_id, "halt", {"t1": {"status": "blocked", "task_id": "t1"}},
    )

    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["value"] == {}
    checkpoint = mgr.load_session(session.session_id).checkpoint.decisions["halt"]
    assert list(checkpoint) == ["t1"]


def test_pending_decisions_audited_in_full(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()
    first = {
        "type": "adjudicate",
        "validator_id": "security",
        "decision": "proceed",
        "justification": "full justification kept for pending decisions",
        "severity": "warn",
    }
    second = {"type": "set_model", "proposed_model": "openai/gpt-5"}

    mgr.update_decision(session.session_id, "pending_decisions", {"t1": first})
    mgr.update_decision(
        session.session_id, "pending_decisions", {"t1": first, "t2": second},
    )

    events = _decision_events(audit_log)
    assert [event["value"] for event in events] == [
        {"t1": first},
        {"t2": second},
    ]
    checkpoint = mgr.load_session(
        session.session_id,
    ).checkpoint.decisions["pending_decisions"]
    assert checkpoint == {"t1": first, "t2": second}


@pytest.mark.parametrize("entry", [
    "not a map",
    None,
    ["not", "a", "map"],
    {},
    {"status": "blocked"},
    {"reason": "line one\nline two", "phase": "execute"},
    {"reason": "x" * 500},
    {"reason": 42, "validator_results": "not a list"},
    {"validator_results": [None, "bad", {"validator_id": "v1"}]},
    {"task_ref": {"nested": "value"}, "status": ["bad"]},
    {"validator_results": [{"validator_id": 12, "severity": "blocker"}]},
])
def test_malformed_halt_entry_does_not_raise(mgr, audit_log, project_root, entry):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()

    mgr.update_decision(session.session_id, "halt", {"task-x": entry})

    events = _decision_events(audit_log)
    assert len(events) == 1
    summary = events[0]["value"]["task-x"]
    assert "sha256" in summary
    assert "task_ref" in summary


@pytest.mark.parametrize("entry", [
    "not a map",
    None,
    [],
    {},
    {"branch": "task/x"},
    {"failed_validators": "not a list"},
    {"failed_validators": [None, {"validator_id": "v1"}]},
    {"attempt": {"unexpected": "map"}, "timestamp": 123},
])
def test_malformed_task_failure_entry_does_not_raise(
    mgr, audit_log, project_root, entry,
):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()

    mgr.update_decision(session.session_id, "task_failure", {"task-x": entry})

    events = _decision_events(audit_log)
    assert len(events) == 1
    summary = events[0]["value"]["task-x"]
    assert "sha256" in summary
    assert "task_ref" in summary


def test_reason_is_single_line_and_capped_at_200_characters():
    summary = summarize_halt_entry("t1", {
        "task_id": "t1",
        "reason": "a" * 100 + "\n" + "b" * 200,
    })
    assert "\n" not in summary["reason"]
    assert len(summary["reason"]) == 200


def test_summary_helpers_omit_absent_fields():
    halt = summarize_halt_entry("t1", {"task_id": "t1", "status": "blocked"})
    assert set(halt) == {"task_ref", "status", "sha256"}
    failure = summarize_task_failure_entry("t2", {"branch": "task/t2"})
    assert set(failure) == {"task_ref", "branch", "sha256"}
