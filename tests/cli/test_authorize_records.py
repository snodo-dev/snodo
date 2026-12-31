"""Authorize and protocol proposal changes are recorded in the audit log.

These tests use a real session store, a real audit log and a real RS256 key
pair in a temporary project.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from snodo.cli.commands import protocol_apply
from snodo.cli.commands.authorize_cmd import authorize_command
from snodo.cli.commands.protocol_apply import protocol_apply_command
from snodo.core.interfaces import AuditError
from snodo.infrastructure.audit import AuditLog, reset_global_audit_log
from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.signing_keys import generate_keypair
from snodo.infrastructure.state import ProjectState, write_state
from snodo.protocol_proposal import consume_protocol_proposal


REPO_PROTOCOL = Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml"
JUSTIFICATION = "Reviewed by the operator"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SNODO_HOME", str(home))
    reset_global_audit_log()
    generate_keypair()
    yield
    reset_global_audit_log()


def _setup_project(tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / ".snodo").mkdir(parents=True)
    write_state(str(project), ProjectState(current_mode="decide"))
    manager = SessionManager()
    session = manager.create_session("decide", str(project))
    monkeypatch.setattr(
        "snodo.cli.commands.authorize_cmd.require_project_root",
        lambda: str(project),
    )
    return project, session.session_id


def _pending(session_id: str):
    return SessionManager().load_session(session_id).checkpoint.decisions


def _adjudicate(task_ref: str) -> dict:
    return {
        "type": "adjudicate",
        "validator_id": "security",
        "severity": "warn",
        "decision": "proceed",
        "justification": JUSTIFICATION,
    }


def _set_model(task_ref: str) -> dict:
    return {
        "type": "set_model",
        "proposed_model": "gemini/gemini-2.0-flash-exp",
        "scope": "coder",
        "justification": JUSTIFICATION,
    }


def _seed_pending(session_id: str, pending: dict) -> None:
    SessionManager().update_decision(session_id, "pending_decisions", pending)


def _audit_events(project: Path):
    audit = AuditLog(str(project / ".snodo" / "audit.log"))
    assert audit.verify_chain()
    events = [
        event for event in audit.events
        if event.event_type == "session_decision_updated"
    ]
    return audit, events


def _audit_text(project: Path) -> str:
    return (project / ".snodo" / "audit.log").read_text(encoding="utf-8")


def _assert_no_signed_record_in_audit(project: Path, records: list[str]) -> None:
    raw = _audit_text(project)
    assert '"key": "decision_records"' not in raw
    assert '"key": "authorized_decisions"' not in raw
    assert "decision_records" not in raw
    assert "authorized_decisions" not in raw
    for record in records:
        assert record not in raw


def test_authorize_yes_records_removal_without_the_signed_record(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {"t_sign": _adjudicate("t_sign")})
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")

    result = authorize_command(SimpleNamespace(task_id="t_sign", yes=False))

    assert result == 0
    captured = capsys.readouterr()
    assert "Decision authorized and signed" in captured.out
    assert "Record ID:" in captured.out
    decisions = _pending(session_id)
    assert "t_sign" not in decisions["pending_decisions"]
    records = decisions["decision_records"]
    assert len(records) == 1
    audit, events = _audit_events(project)
    assert len([e for e in audit.events if e.event_type == "session_decision_updated"]) == 1
    assert events[0].data == {
        "op": "session_decision_updated",
        "session_id": session_id,
        "key": "pending_decisions",
        "value": {},
        "removed": ["t_sign"],
    }
    _assert_no_signed_record_in_audit(project, records)


def test_authorize_reject_records_removal_without_the_signed_record(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {"t_reject": _adjudicate("t_reject")})
    monkeypatch.setattr("builtins.input", lambda _prompt: "r")

    result = authorize_command(SimpleNamespace(task_id="t_reject", yes=False))

    assert result == 0
    captured = capsys.readouterr()
    assert "Decision rejected and recorded." in captured.out
    assert "Record ID:" in captured.out
    decisions = _pending(session_id)
    assert "t_reject" not in decisions["pending_decisions"]
    records = decisions["decision_records"]
    assert len(records) == 1
    audit, events = _audit_events(project)
    assert len(audit.events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["value"] == {}
    assert events[0].data["removed"] == ["t_reject"]
    _assert_no_signed_record_in_audit(project, records)


def test_authorize_set_model_keeps_authorized_decisions_out_of_audit(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {"t_model": _set_model("t_model")})

    result = authorize_command(SimpleNamespace(task_id="t_model", yes=True))

    assert result == 0
    assert "Record ID:" in capsys.readouterr().out
    decisions = _pending(session_id)
    assert "t_model" not in decisions["pending_decisions"]
    records = decisions["authorized_decisions"]
    assert len(records) == 1
    audit, events = _audit_events(project)
    assert len(audit.events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["removed"] == ["t_model"]
    _assert_no_signed_record_in_audit(project, records)


def test_reject_all_records_all_removed_entries_once(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {
        "t_two": _adjudicate("t_two"),
        "t_one": _adjudicate("t_one"),
        "protocol": {
            "type": "protocol_edit",
            "justification": "Add a validator",
        },
    })
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")

    result = authorize_command(
        SimpleNamespace(task_id=None, yes=False, reject_all=True)
    )

    assert result == 0
    assert "2 decision(s) rejected and recorded." in capsys.readouterr().out
    decisions = _pending(session_id)
    assert decisions["pending_decisions"] == {
        "protocol": {
            "type": "protocol_edit",
            "justification": "Add a validator",
        },
    }
    records = decisions["decision_records"]
    assert len(records) == 2
    audit, events = _audit_events(project)
    assert len(audit.events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["value"] == {}
    assert events[0].data["removed"] == ["t_one", "t_two"]
    _assert_no_signed_record_in_audit(project, records)


def test_cancelled_authorize_writes_nothing(tmp_path, monkeypatch, capsys):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {"t_cancel": _adjudicate("t_cancel")})
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")

    result = authorize_command(SimpleNamespace(task_id="t_cancel", yes=False))

    assert result == 1
    assert "Cancelled." in capsys.readouterr().err
    assert not (project / ".snodo" / "audit.log").exists()
    decisions = _pending(session_id)
    assert "t_cancel" in decisions["pending_decisions"]
    assert decisions.get("decision_records", []) == []


def _protocol_proposal(project: Path) -> dict:
    protocol_path = project / ".snodo" / "protocol.yml"
    protocol_path.write_text(REPO_PROTOCOL.read_text(encoding="utf-8"))
    validator = yaml.safe_load(protocol_path.read_text(encoding="utf-8"))["validators"][0]
    return {
        "type": "protocol_edit",
        "edits": [
            {"validator_id": validator["validator_id"], "phase": "post_execute"}
        ],
        "etag": hashlib.sha256(protocol_path.read_bytes()).hexdigest(),
        "justification": "Move the first validator to post-execute",
        "evidence_refs": ["t1"],
        "proposed_by": "agent",
        "timestamp": "2026-12-20T10:00:00+00:00",
        "status": "pending",
    }


def test_applying_a_protocol_proposal_records_its_removal(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    proposal = _protocol_proposal(project)
    _seed_pending(session_id, {"protocol": proposal})
    monkeypatch.setattr(
        protocol_apply, "require_project_root", lambda: str(project),
    )
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")

    result = protocol_apply_command()

    assert result == 0
    assert "Applied the protocol change." in capsys.readouterr().out
    assert "protocol" not in _pending(session_id)["pending_decisions"]
    audit, events = _audit_events(project)
    assert len(audit.events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["value"] == {}
    assert events[0].data["removed"] == ["protocol"]


def test_rejecting_a_protocol_proposal_records_its_removal(
    tmp_path, monkeypatch,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    proposal = _protocol_proposal(project)
    _seed_pending(session_id, {"protocol": proposal})

    assert consume_protocol_proposal(str(project), proposal) is True

    assert "protocol" not in _pending(session_id)["pending_decisions"]
    audit, events = _audit_events(project)
    assert len(audit.events) == 1
    assert events[0].data["key"] == "pending_decisions"
    assert events[0].data["value"] == {}
    assert events[0].data["removed"] == ["protocol"]


def test_unwritable_or_unopenable_audit_still_settles_the_decision(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {"t_open_fail": _adjudicate("t_open_fail")})
    audit_path = project / ".snodo" / "audit.log"
    audit_path.write_text("{not valid json\n", encoding="utf-8")

    result = authorize_command(SimpleNamespace(task_id="t_open_fail", yes=True))

    assert result == 0
    captured = capsys.readouterr()
    assert "Record ID:" in captured.out
    assert "could not be recorded" in captured.err.lower()
    decisions = _pending(session_id)
    assert "t_open_fail" not in decisions["pending_decisions"]
    assert len(decisions["decision_records"]) == 1
    assert audit_path.read_text(encoding="utf-8") == "{not valid json\n"


def test_audit_write_failure_still_settles_the_decision(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    _seed_pending(session_id, {"t_write_fail": _adjudicate("t_write_fail")})

    def fail_append(*_args, **_kwargs):
        raise AuditError("audit disk is full")

    monkeypatch.setattr(AuditLog, "append_event", fail_append)

    result = authorize_command(SimpleNamespace(task_id="t_write_fail", yes=True))

    assert result == 0
    captured = capsys.readouterr()
    assert "Record ID:" in captured.out
    assert "could not be recorded" in captured.err.lower()
    decisions = _pending(session_id)
    assert "t_write_fail" not in decisions["pending_decisions"]
    assert len(decisions["decision_records"]) == 1


def test_protocol_proposal_removal_survives_an_unopenable_audit_log(
    tmp_path, monkeypatch, capsys,
):
    project, session_id = _setup_project(tmp_path, monkeypatch)
    proposal = _protocol_proposal(project)
    _seed_pending(session_id, {"protocol": proposal})
    (project / ".snodo" / "audit.log").write_text(
        "{not valid json\n", encoding="utf-8",
    )

    assert consume_protocol_proposal(str(project), proposal) is True

    assert "protocol" not in _pending(session_id)["pending_decisions"]
    assert "could not be recorded" in capsys.readouterr().err.lower()
