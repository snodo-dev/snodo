"""The session store for requests from an orchestrator to the person (ADR 083)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from snodo.infrastructure.operator_requests import (
    DECISION_KEY,
    MAX_COMMAND_CHARS,
    MAX_OPEN_REQUESTS,
    MAX_TEXT_CHARS,
    OperatorRequestError,
    add_request,
    end_request,
    open_requests,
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
    return _seed_project(tmp_path / "project", "github.com/test/operator-requests")


@pytest.fixture
def other_project_root(tmp_path):
    return _seed_project(tmp_path / "other", "github.com/test/other-project")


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


def test_request_is_kept_in_the_session_checkpoint_under_its_decision_key(
    mgr, project_root,
):
    session = mgr.create_session("producer", project_root)
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)

    request = add_request(
        mgr,
        session.session_id,
        "Please cut the release",
        "orchestrator",
        command="snodo run --plan release",
        plan="release-1",
        task="cut-tag",
        now=now,
    )

    assert request["id"].startswith("req_")
    assert request == {
        "id": request["id"],
        "text": "Please cut the release",
        "asked_by": "orchestrator",
        "asked_at": "2026-12-31T10:00:00+00:00",
        "command": "snodo run --plan release",
        "plan": "release-1",
        "task": "cut-tag",
    }
    stored = mgr.load_session(session.session_id).checkpoint.decisions[DECISION_KEY]
    assert stored == {request["id"]: request}
    assert "pending_decisions" not in mgr.load_session(
        session.session_id
    ).checkpoint.decisions


def test_optional_fields_are_absent_when_not_given(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    request = add_request(mgr, session, "I need a login", "planner")
    assert set(request) == {"id", "text", "asked_by", "asked_at"}
    assert request["id"].startswith("req_")


@pytest.mark.parametrize(
    "text, reason",
    [
        ("", "1 to 500"),
        ("   ", "1 to 500"),
        ("x" * (MAX_TEXT_CHARS + 1), "500"),
        ("line one\nline two", "control"),
        ("\x1b[31mred\x1b[0m", "control"),
    ],
)
def test_text_limits_and_control_characters_are_refused(
    mgr, project_root, text, reason,
):
    session = mgr.create_session("producer", project_root)
    with pytest.raises(OperatorRequestError, match=reason):
        add_request(mgr, session.session_id, text, "orchestrator")
    assert mgr.load_session(session.session_id).checkpoint.decisions == {}


def test_text_at_its_bound_is_accepted(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    text = "x" * MAX_TEXT_CHARS
    request = add_request(mgr, session.session_id, text, "orchestrator")
    assert request["text"] == text


@pytest.mark.parametrize(
    "command, reason",
    [
        ("ls -la", "start with 'snodo '"),
        ("snodo", "start with 'snodo '"),
        ("snodo run\nsnodo other", "one line"),
        ("snodo \x1b[31mrun", "control"),
        ("snodo " + "x" * (MAX_COMMAND_CHARS - 5), "300"),
    ],
)
def test_command_must_be_one_snodo_line(mgr, project_root, command, reason):
    session = mgr.create_session("producer", project_root)
    with pytest.raises(OperatorRequestError, match=reason):
        add_request(
            mgr, session.session_id, "Please run this", "orchestrator",
            command=command,
        )


def test_command_at_its_bound_is_accepted(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    command = "snodo " + "x" * (MAX_COMMAND_CHARS - len("snodo "))
    request = add_request(
        mgr, session.session_id, "Please run this", "orchestrator",
        command=command,
    )
    assert request["command"] == command


@pytest.mark.parametrize(
    "command",
    [
        "snodo authorize 1.2_x",
        'snodo run "fix the total"',
        "snodo queue run 0.65.0",
        "snodo run 'fix the total'",
        "snodo run --plan release-1",
        "snodo run 'done!'",
    ],
)
def test_one_simple_snodo_command_is_accepted(mgr, project_root, command):
    session = mgr.create_session("producer", project_root)
    request = add_request(
        mgr, session.session_id, "Please run this", "orchestrator",
        command=command,
    )
    assert request["command"] == command


@pytest.mark.parametrize(
    "command",
    [
        "snodo status; other-command",
        "snodo run & other-command",
        "snodo run && other-command",
        "snodo run | other-command",
        "snodo run || other-command",
        "snodo run `other-command`",
        "snodo run $(other-command)",
        "snodo run $HOME",
        "snodo run > out.txt",
        "snodo run < in.txt",
        "snodo run\nsnodo other",
        'snodo run "fix the total',
        "snodoo run",
        "snodo2 run",
        'snodo run "$(other-command)"',
        "snodo run '`other-command`'",
        "snodo !!",
        'snodo run "done!"',
        "snodo !make",
    ],
)
def test_second_command_or_shell_expansion_is_refused(
    mgr, project_root, command,
):
    session = mgr.create_session("producer", project_root)
    with pytest.raises(OperatorRequestError, match="command must"):
        add_request(
            mgr, session.session_id, "Please run this", "orchestrator",
            command=command,
        )


def test_a_stored_request_with_an_unsafe_command_is_given_without_its_command(
    mgr, project_root,
):
    session = mgr.create_session("producer", project_root)
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    request = add_request(
        mgr, session.session_id, "Please cut the release", "orchestrator",
        command="snodo run --plan release", now=now,
    )
    stored = dict(mgr.load_session(session.session_id).checkpoint.decisions[
        DECISION_KEY
    ])
    stored[request["id"]] = {
        **stored[request["id"]],
        "command": "snodo run; other-command",
    }
    mgr.update_decision(session.session_id, DECISION_KEY, stored)

    given = open_requests(mgr, project_root, now=now)
    assert given == [{
        "id": request["id"],
        "text": "Please cut the release",
        "asked_by": "orchestrator",
        "asked_at": "2026-12-31T10:00:00+00:00",
    }]
    assert "command" not in given[0]


@pytest.mark.parametrize("field", ["asked_by", "plan", "task"])
def test_control_characters_are_refused_in_every_string_field(
    mgr, project_root, field,
):
    session = mgr.create_session("producer", project_root)
    values = {
        "asked_by": "orchestrator",
        "plan": "release-1",
        "task": "cut-tag",
    }
    values[field] = "bad\x1b[2Jvalue"
    with pytest.raises(OperatorRequestError, match="control"):
        add_request(
            mgr, session.session_id, "Please cut the release",
            values["asked_by"], plan=values["plan"], task=values["task"],
        )


@pytest.mark.parametrize("field", ["plan", "task"])
@pytest.mark.parametrize("value", ["", "a/b", "with space", "x" * 121])
def test_plan_and_task_are_strict_references(mgr, project_root, field, value):
    session = mgr.create_session("producer", project_root)
    kwargs = {field: value}
    with pytest.raises(OperatorRequestError, match=field):
        add_request(
            mgr, session.session_id, "Please cut the release", "orchestrator",
            **kwargs,
        )


def test_asked_by_is_bounded_and_required(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    for value in ["", " ", "x" * 121]:
        with pytest.raises(OperatorRequestError, match="asked_by"):
            add_request(mgr, session.session_id, "A request", value)


def test_at_most_twenty_open_requests_of_a_project(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    requests = [
        add_request(
            mgr, session.session_id, f"Request {index}", "orchestrator",
            now=now + timedelta(seconds=index),
        )
        for index in range(MAX_OPEN_REQUESTS)
    ]
    assert len(open_requests(mgr, project_root, now=now)) == MAX_OPEN_REQUESTS

    with pytest.raises(OperatorRequestError, match="end one"):
        add_request(
            mgr, session.session_id, "One too many", "orchestrator",
            now=now + timedelta(seconds=MAX_OPEN_REQUESTS),
        )

    end_request(mgr, session.session_id, requests[0]["id"])
    accepted = add_request(
        mgr, session.session_id, "Now there is room", "orchestrator",
        now=now + timedelta(seconds=MAX_OPEN_REQUESTS + 1),
    )
    assert accepted["id"] in {
        item["id"] for item in open_requests(mgr, project_root, now=now)
    }


def test_the_limit_counts_open_requests_across_sessions_of_a_project(
    mgr, project_root,
):
    first = mgr.create_session("producer", project_root)
    second = mgr.create_session("planner", project_root)
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    for index in range(MAX_OPEN_REQUESTS):
        target = first if index % 2 == 0 else second
        add_request(
            mgr, target.session_id, f"Request {index}", "orchestrator",
            now=now + timedelta(seconds=index),
        )
    with pytest.raises(OperatorRequestError, match="end one"):
        add_request(mgr, second.session_id, "One too many", "orchestrator", now=now)


def test_a_request_older_than_seven_days_is_not_given_any_more(
    mgr, project_root,
):
    session = mgr.create_session("producer", project_root)
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    old = add_request(
        mgr, session.session_id, "Old request", "orchestrator", now=now,
    )
    fresh = add_request(
        mgr, session.session_id, "Fresh request", "orchestrator",
        now=now + timedelta(days=1),
    )

    assert open_requests(mgr, project_root, now=now + timedelta(days=7)) == [
        old, fresh,
    ]
    assert open_requests(
        mgr, project_root, now=now + timedelta(days=7, seconds=1)
    ) == [fresh]
    assert open_requests(
        mgr, project_root, now=now + timedelta(days=8)
    ) == [fresh]
    assert open_requests(
        mgr, project_root, now=now + timedelta(days=8, seconds=1)
    ) == []


def test_adding_and_ending_each_write_one_decision_event(
    mgr, audit_log, project_root,
):
    session = mgr.create_session("producer", project_root)
    audit_log.reset_mock()

    request = add_request(
        mgr, session.session_id, "Please cut the release", "orchestrator",
    )
    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["session_id"] == session.session_id
    assert events[0]["key"] == DECISION_KEY
    assert events[0]["value"] == {request["id"]: request}
    assert "removed" not in events[0]

    audit_log.reset_mock()
    ended = end_request(mgr, session.session_id, request["id"])
    assert ended == request
    events = _decision_events(audit_log)
    assert len(events) == 1
    assert events[0]["session_id"] == session.session_id
    assert events[0]["key"] == DECISION_KEY
    assert events[0]["value"] == {}
    assert events[0]["removed"] == [request["id"]]
    assert mgr.load_session(session.session_id).checkpoint.decisions[DECISION_KEY] == {}


def test_end_removes_only_the_named_request(mgr, project_root):
    session = mgr.create_session("producer", project_root)
    first = add_request(mgr, session.session_id, "First", "orchestrator")
    second = add_request(mgr, session.session_id, "Second", "orchestrator")
    ended = end_request(mgr, session, first["id"])
    assert ended == first
    stored = mgr.load_session(session.session_id).checkpoint.decisions[DECISION_KEY]
    assert stored == {second["id"]: second}
    with pytest.raises(OperatorRequestError, match="not found"):
        end_request(mgr, session.session_id, first["id"])
    with pytest.raises(OperatorRequestError, match="req_"):
        end_request(mgr, session.session_id, "ticket-1")


def test_open_requests_of_two_sessions_of_one_project_are_together_oldest_first(
    mgr, project_root, other_project_root,
):
    first = mgr.create_session("producer", project_root)
    second = mgr.create_session("planner", project_root)
    other = mgr.create_session("producer", other_project_root)
    base = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)

    later = add_request(
        mgr, first.session_id, "Later in first session", "producer",
        now=base + timedelta(minutes=10),
    )
    earlier = add_request(
        mgr, second.session_id, "Earlier in second session", "planner",
        now=base,
    )
    newest = add_request(
        mgr, first.session_id, "Newest", "producer",
        now=base + timedelta(minutes=20),
    )
    other_request = add_request(
        mgr, other.session_id, "Other project", "producer", now=base,
    )

    assert open_requests(mgr, project_root, now=base) == [
        earlier, later, newest,
    ]
    assert open_requests(mgr, other_project_root, now=base) == [other_request]
