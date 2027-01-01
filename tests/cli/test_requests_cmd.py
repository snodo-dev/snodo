"""Tests for the top-level ``snodo requests`` command (ADR 083).

FILE: tests/cli/test_requests_cmd.py

Covers points 1-5: oldest-first listing with copyable command, the agent-text
notice, ``--done`` and unknown ids, the empty case, and the versioned JSON data.
Also covers the audit event for ending a request, audit failures, and the
relative time shown in the human list.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from snodo.cli.commands.requests_cmd import requests_command
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.operator_requests import add_request, open_requests
from snodo.infrastructure.session import SessionManager


def _seed_project(path, project_id):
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
    return _seed_project(tmp_path / "project", "github.com/test/requests-cli")


@pytest.fixture
def mgr(sessions_dir):
    return SessionManager(sessions_dir=sessions_dir)


def _run(project_root, mgr, **kwargs):
    args = SimpleNamespace(done=kwargs.get("done"), json=kwargs.get("json", False))
    real_manager = SessionManager

    def make_manager(audit_log=None, sessions_dir=None):
        return real_manager(
            audit_log=audit_log,
            sessions_dir=sessions_dir or mgr.sessions_dir,
        )

    with patch(
        "snodo.infrastructure.paths.require_project_root",
        return_value=project_root,
    ), patch(
        "snodo.infrastructure.session.SessionManager",
        side_effect=make_manager,
    ):
        return requests_command(args)


def _seed_two(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    start = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    first = add_request(
        mgr, session.session_id, "Please cut the release", "planner",
        command="snodo run --plan release", plan="release-1", task="cut-tag",
        now=start,
    )
    second = add_request(
        mgr, session.session_id, "Please log in again", "coder",
        now=start + timedelta(minutes=5),
    )
    return first, second


def _audit_path(project_root):
    return Path(project_root) / ".snodo" / "audit.log"


def _decision_events(project_root):
    path = _audit_path(project_root)
    if not path.exists():
        return []
    return AuditLog(str(path)).get_history("session_decision_updated")


def test_list_shows_fields_oldest_first_and_command_on_own_line(
    project_root, mgr, capsys,
):
    first, second = _seed_two(mgr, project_root)

    assert _run(project_root, mgr) == 0
    out = capsys.readouterr().out

    assert out.index(first["id"]) < out.index(second["id"])
    assert "planner" in out
    assert "Please cut the release" in out
    assert first["asked_at"] not in out
    assert "ago" in out or "just now" in out
    assert "release-1" in out
    assert "cut-tag" in out
    assert "snodo run --plan release" in out.splitlines()
    assert "coder" in out
    assert "Please log in again" in out


def test_list_says_these_are_agent_texts_and_nothing_was_run(
    project_root, mgr, capsys,
):
    _seed_two(mgr, project_root)
    assert _run(project_root, mgr) == 0
    out = capsys.readouterr().out
    assert "texts of agents" in out
    assert "nothing has been run" in out


def test_list_shows_relative_time_in_words_and_json_keeps_timestamp(
    project_root, mgr, capsys,
):
    session = mgr.create_session("producer", project_root)
    asked_at = datetime.now(UTC) - timedelta(minutes=12, seconds=30)
    add_request(
        mgr, session.session_id, "Please check the release", "planner",
        now=asked_at,
    )

    assert _run(project_root, mgr) == 0
    out = capsys.readouterr().out
    assert "12 minutes ago" in out
    assert asked_at.isoformat() not in out

    assert _run(project_root, mgr, json=True) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["requests"][0]["asked_at"] == asked_at.isoformat()


def test_done_ends_request_and_unknown_id_is_error(project_root, mgr, capsys):
    first, second = _seed_two(mgr, project_root)

    assert _run(project_root, mgr, done=first["id"]) == 0
    assert "Ended request" in capsys.readouterr().out
    remaining = open_requests(mgr, project_root, now=datetime(2026, 12, 31, 11, 0, tzinfo=UTC))
    assert [r["id"] for r in remaining] == [second["id"]]

    assert _run(project_root, mgr, done="req_doesnotexist") == 1
    captured = capsys.readouterr()
    assert "not found" in captured.err.lower()
    assert captured.out == ""


def test_done_writes_one_decision_event_with_removed_id(
    project_root, mgr, capsys,
):
    first, second = _seed_two(mgr, project_root)
    assert _decision_events(project_root) == []

    assert _run(project_root, mgr, done=first["id"]) == 0
    capsys.readouterr()

    events = _decision_events(project_root)
    assert len(events) == 1
    assert events[0].event_type == "session_decision_updated"
    assert events[0].data["key"] == "operator_requests"
    assert events[0].data["removed"] == [first["id"]]
    assert events[0].data["value"] == {}


def test_done_still_ends_when_audit_log_cannot_be_opened(
    project_root, mgr, capsys,
):
    first, second = _seed_two(mgr, project_root)
    _audit_path(project_root).write_text("not a valid audit log\n")

    assert _run(project_root, mgr, done=first["id"]) == 0
    captured = capsys.readouterr()
    assert "Ended request" in captured.out
    assert "could not be recorded" in captured.err.lower()
    remaining = open_requests(
        mgr, project_root, now=datetime(2026, 12, 31, 11, 0, tzinfo=UTC),
    )
    assert [r["id"] for r in remaining] == [second["id"]]


def test_done_still_ends_when_audit_log_cannot_be_written(
    project_root, mgr, capsys, monkeypatch,
):
    first, second = _seed_two(mgr, project_root)

    def fail_append(self, event_type, data):
        raise RuntimeError("disk full")

    monkeypatch.setattr(AuditLog, "append_event", fail_append)

    assert _run(project_root, mgr, done=first["id"]) == 0
    captured = capsys.readouterr()
    assert "Ended request" in captured.out
    assert "could not be recorded" in captured.err.lower()
    remaining = open_requests(
        mgr, project_root, now=datetime(2026, 12, 31, 11, 0, tzinfo=UTC),
    )
    assert [r["id"] for r in remaining] == [second["id"]]


def test_unknown_id_writes_nothing_to_audit_log(project_root, mgr, capsys):
    _seed_two(mgr, project_root)
    audit_path = _audit_path(project_root)
    assert not audit_path.exists()

    assert _run(project_root, mgr, done="req_doesnotexist") == 1
    captured = capsys.readouterr()
    assert "not found" in captured.err.lower()
    assert not audit_path.exists()
    assert _decision_events(project_root) == []


def test_no_open_requests_says_so_and_exits_zero(project_root, mgr, capsys):
    assert _run(project_root, mgr) == 0
    assert "No open requests." in capsys.readouterr().out


def test_json_has_schema_and_same_data(project_root, mgr, capsys):
    first, second = _seed_two(mgr, project_root)
    assert _run(project_root, mgr, json=True) == 0
    data = json.loads(capsys.readouterr().out)

    assert data["schema"] == "snodo.requests.v1"
    assert data["ok"] is True
    assert [r["id"] for r in data["requests"]] == [first["id"], second["id"]]
    assert data["requests"][0] == {
        "id": first["id"],
        "text": "Please cut the release",
        "asked_by": "planner",
        "asked_at": first["asked_at"],
        "command": "snodo run --plan release",
        "plan": "release-1",
        "task": "cut-tag",
    }
    assert "command" not in data["requests"][1]
    assert set(data["requests"][1]) == {"id", "text", "asked_by", "asked_at"}


def test_json_empty_list_carries_schema(project_root, mgr, capsys):
    assert _run(project_root, mgr, json=True) == 0
    data = json.loads(capsys.readouterr().out)
    assert data == {"schema": "snodo.requests.v1", "ok": True, "requests": []}


def test_json_unknown_done_id_is_error_object(project_root, mgr, capsys):
    assert _run(project_root, mgr, done="req_unknown", json=True) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "snodo.requests.v1"
    assert data["ok"] is False
    assert "not found" in data["error"].lower()


def test_display_redacts_likely_secrets(project_root, mgr, capsys):
    session = mgr.create_session("producer", project_root)
    add_request(
        mgr, session.session_id,
        "Use token sk-abcdefghijklmnop and Bearer abcdefghijklmnop",
        "planner",
        command="snodo logs j_1 --token=secretvalue",
        now=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
    )
    assert _run(project_root, mgr) == 0
    out = capsys.readouterr().out
    assert "sk-abcdefghijklmnop" not in out
    assert "abcdefghijklmnop" not in out
    assert "[REDACTED]" in out


def test_outside_project_says_so(project_root, mgr, capsys):
    with patch(
        "snodo.infrastructure.paths.require_project_root",
        side_effect=SystemExit("Error: Not inside a Snodo project"),
    ):
        with pytest.raises(SystemExit):
            requests_command(SimpleNamespace(done=None, json=False))
        assert requests_command(
            SimpleNamespace(done=None, json=True)
        ) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "snodo.requests.v1"
    assert data["ok"] is False


@pytest.mark.parametrize("fail", [False, True])
def test_done_starts_cloud_pass_without_changing_answer(
    project_root, mgr, capsys, monkeypatch, fail,
):
    from unittest.mock import Mock

    first, _ = _seed_two(mgr, project_root)
    push = Mock(side_effect=RuntimeError("offline") if fail else None)
    monkeypatch.setattr("snodo.cli.commands.requests_cmd.push_pending_events", push)
    assert _run(project_root, mgr, done=first["id"]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"Ended request {first['id']}.\n"
    assert captured.err == ""
    push.assert_called_once_with(project_root)


def test_done_refusal_does_not_start_cloud_pass(project_root, mgr, monkeypatch):
    from unittest.mock import Mock

    push = Mock()
    monkeypatch.setattr("snodo.cli.commands.requests_cmd.push_pending_events", push)
    assert _run(project_root, mgr, done="req_unknown") == 1
    push.assert_not_called()
