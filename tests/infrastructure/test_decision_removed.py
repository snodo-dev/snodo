"""Removed decision entries are named in the session_decision_updated event."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from snodo.infrastructure.cloud_sync import CloudSyncDispatcher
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
    return _seed_project(tmp_path / "project", "github.com/test/decision-removed")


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


def _decision(task_ref: str, content: str = "waiting") -> dict:
    return {"type": "adjudicate", "task_ref": task_ref, "justification": content}


def test_one_of_two_removed_is_named(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    first = _decision("t1")
    second = _decision("t2")
    mgr.update_decision(
        session.session_id, "pending_decisions", {"t1": first, "t2": second},
    )
    audit_log.reset_mock()

    mgr.update_decision(session.session_id, "pending_decisions", {"t1": first})

    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["value"] == {}
    assert events[0]["removed"] == ["t2"]


def test_both_removed_are_named_sorted_without_content(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    mgr.update_decision(
        session.session_id, "pending_decisions", {
            "t2": _decision("t2", "SECRET SECOND"),
            "t1": _decision("t1", "SECRET FIRST"),
        },
    )
    audit_log.reset_mock()

    mgr.update_decision(session.session_id, "pending_decisions", {})

    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["value"] == {}
    assert events[0]["removed"] == ["t1", "t2"]
    serialized = json.dumps(events[0])
    assert "SECRET" not in serialized
    assert "justification" not in serialized


def test_one_removed_and_another_changed_in_same_update(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    first = _decision("t1")
    second = _decision("t2")
    mgr.update_decision(
        session.session_id, "pending_decisions", {"t1": first, "t2": second},
    )
    audit_log.reset_mock()
    changed = _decision("t1", "answered")
    changed["decision"] = "proceed"

    mgr.update_decision(
        session.session_id, "pending_decisions", {"t1": changed},
    )

    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["value"] == {"t1": changed}
    assert events[0]["removed"] == ["t2"]


def test_call_removal_records_protocol_name(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    value = {"protocol": {"type": "call"}, "t1": _decision("t1")}
    mgr.update_decision(session.session_id, "pending_decisions", value)
    audit_log.reset_mock()

    mgr.update_decision(
        session.session_id, "pending_decisions", {"t1": _decision("t1")},
    )

    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["removed"] == ["protocol"]


def test_nothing_removed_event_is_unchanged(mgr, audit_log, project_root):
    session = mgr.create_session("producer", project_root)
    mgr.update_decision(
        session.session_id, "pending_decisions", {"t1": _decision("t1")},
    )
    audit_log.reset_mock()
    second = _decision("t2")

    mgr.update_decision(
        session.session_id, "pending_decisions",
        {"t1": _decision("t1"), "t2": second},
    )

    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0] == {
        "op": "session_decision_updated",
        "session_id": session.session_id,
        "key": "pending_decisions",
        "value": {"t2": second},
    }
    assert "removed" not in events[0]


def test_other_map_key_reports_removed_and_classification_stays_silent(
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
        session.session_id, "halt", {
            "t1": {"status": "blocked", "task_id": "t1"},
        },
    )
    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["value"] == {}
    assert events[0]["removed"] == ["t2"]

    audit_log.reset_mock()
    mgr.update_decision(
        session.session_id, "classification", {"t1": {"flow_type": "feature"}},
    )
    mgr.update_decision(session.session_id, "classification", {})
    assert _decision_events(audit_log) == []


def test_removed_field_is_in_what_is_sent_to_cloud(tmp_path):
    from snodo.infrastructure.cloud_lease import CloudLease

    event = SimpleNamespace(
        sequence=1,
        timestamp="2026-12-31T00:00:00+00:00",
        event_type="session_decision_updated",
        project_id="local:test",
        data={
            "op": "session_decision_updated",
            "session_id": "sess_removed",
            "key": "pending_decisions",
            "value": {},
            "removed": ["t2"],
        },
        previous_hash="",
        event_hash="abc",
    )
    calls = []

    def mock_post(url, content=None, headers=None, **kwargs):
        calls.append((str(url), json.loads(content) if content else None))
        response = MagicMock()
        if str(url).endswith("/m"):
            response.status_code = 200
            response.json.return_value = {
                "jti": "lease-removed",
                "token": "lease-token",
                "expires_at": "2030-01-01T00:00:00+00:00",
                "interface_version": 5,
            }
        else:
            response.status_code = 200
            response.text = "ok"
        return response

    lease = CloudLease(
        jti="lease-removed", token="lease-token",
        expires_at="2030-01-01T00:00:00+00:00", cadence_s=60,
        interface_version=5,
    )
    with patch("httpx.post", side_effect=mock_post), \
            patch("snodo.infrastructure.cloud_lease.get_admission_lease", return_value=lease), \
            patch("snodo.infrastructure.cloud_lease.get_current_lease", return_value=lease):
        outcome, reason, _ = CloudSyncDispatcher()._post_batch(
            "sess_removed", str(tmp_path), [event], "key", "https://api.test",
            lease_url="https://app.test",
        )

    assert outcome == "delivered", reason
    ingest = next(body for url, body in calls if "/i/" in url)
    sent = ingest["events"][0]
    assert sent["event_type"] == "session_decision_updated"
    assert sent["data"]["removed"] == ["t2"]
