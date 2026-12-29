"""A run tells the cloud it started, even before any plan status is written."""

import json
import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from snodo.cli.commands.run_cmd import _execute_task, _retry_task
from snodo.compiler.models import Mode, Protocol, Validator
from snodo.core.interfaces import Task
from snodo.engine.closure import ClosureNode
from snodo.infrastructure import cloud_lease, cloud_liveness
from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.state import ProjectState, write_state

_TEST_CONFIG = {
    "cloud": {
        "sync_enabled": True,
        "api_key": "sndo_live_testkey",
        "api_url": "https://api.snodo.test",
    },
}
_DISABLED_CONFIG = {
    "cloud": {"sync_enabled": False, "api_key": "sndo_live_testkey"},
}


class _Posts:
    """Stand-in for the network: records liveness posts or fails them."""

    def __init__(self, *, fail=False):
        self.calls = []
        self.attempts = 0
        self.fail = fail

    def __call__(self, url, **kwargs):
        self.attempts += 1
        if self.fail:
            raise RuntimeError("network unavailable")
        self.calls.append((url, json.loads(kwargs["content"])))
        return SimpleNamespace(status_code=204, text="")


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / ".snodo").mkdir()
    (tmp_path / ".snodo" / "project.json").write_text(json.dumps({
        "project.id": "local:test123", "scope": "local",
    }))
    monkeypatch.chdir(tmp_path)
    for key in (
        "SNODO_JOB_ID", "SNODO_PLAN_JOB", "SNODO_BENCHMARK",
        "SNODO_PROJECT_ROOT", "SNODO_WORKTREE_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


@pytest.fixture(autouse=True)
def _cloud(project):
    lease = cloud_lease.CloudLease("ls_start", "tok_start", time.time() + 3600)
    with patch.object(cloud_lease, "get_current_lease", return_value=lease), \
         patch.object(cloud_lease, "get_admission_lease", return_value=lease), \
         patch.object(cloud_liveness, "_schedule_floor"), \
         patch.object(cloud_liveness, "push_pending_events"), \
         patch("snodo.config.ConfigManager") as config:
        config.return_value.load.return_value = _TEST_CONFIG
        yield config


def _protocol():
    return Protocol(
        protocol_id="test",
        name="Test",
        version="1.0.0",
        initial_mode="producer",
        modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
        validators=[Validator(validator_id="v1", validator_type="security")],
    )


def _execute(project, posts, *, mock=False, coder=None, seen_at_check=None):
    task = Task(id="task_start", spec="Do the work")
    session = SimpleNamespace(session_id="sess_start", mode="producer")
    args = SimpleNamespace(
        model="test-model", protocol=".snodo/protocol.yml", no_isolation=True,
        retain_worktree=False, mock=mock, coder=coder, mode=None, module=None,
        resume=None, plan=None, plan_wave=None, fresh_start=False,
        audit_log=None, session_manager=None,
    )
    closure = ClosureNode(task_id=task.id, depth=0, outcome="resolved")

    def run_to_closure(*_args, **_kwargs):
        cloud_liveness.wait_for_pushes()
        if seen_at_check is not None:
            seen_at_check.append(len(posts.calls))
        return {}, closure

    with patch("snodo.engine.closure.run_to_closure", side_effect=run_to_closure), \
         patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
         patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(session, "producer")), \
         patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"), \
         patch("snodo.infrastructure.worktree.teardown_task_worktree"), \
         patch("snodo.cli.commands.run_cmd._build_graph", return_value=(MagicMock(), None)), \
         patch("snodo.cli.commands.run_cmd._report_closure", return_value=0), \
         patch("snodo.cli.commands.run_cmd._should_auto_merge", return_value=False), \
         patch("snodo.cli.commands.run_cmd.provider_env", lambda _m: nullcontext()), \
         patch("httpx.post", posts):
        return _execute_task(args, _protocol(), task, "test-model")


def test_run_sends_its_first_message_before_the_first_check(project):
    posts = _Posts()
    seen = []

    assert _execute(project, posts, seen_at_check=seen) == 0

    assert seen == [1], "the start message had not gone out before the first check"
    assert len(posts.calls) == 1
    _, body = posts.calls[0]
    assert body["session_id"] == "sess_start"
    assert [task["id"] for task in body["tasks"]] == ["task_start"]


def test_retried_run_sends_its_first_message_before_the_first_check(project):
    mode = "producer"
    write_state(str(project), ProjectState(current_mode=mode))
    manager = SessionManager()
    session = manager.create_session(mode, str(project))
    task_id = "task_retry"
    manager.update_decision(session.session_id, "task_failure", {
        task_id: {
            "spec": "Retry this", "original_spec": "Retry this",
            "branch": "task/task_retry/retry-this", "attempt": 1,
            "phase": "execute", "failed_validators": [], "files_changed": [],
        },
    })
    args = SimpleNamespace(
        protocol=".snodo/protocol.yml", model="test-model", mock=False,
        coder=None, mode=None, module=None, description=None,
        append_spec=None, replace_spec=None, plan=None, plan_wave=None,
        fresh_start=False, retain_worktree=False, no_isolation=True,
        audit_log=None, session_manager=manager,
    )
    posts = _Posts()
    seen = []
    closure = ClosureNode(task_id=task_id, depth=0, outcome="resolved")

    def run_to_closure(*_args, **_kwargs):
        cloud_liveness.wait_for_pushes()
        seen.append(len(posts.calls))
        return {}, closure

    with patch("snodo.cli.commands.run_cmd.load_protocol", return_value=_protocol()), \
         patch("snodo.engine.closure.run_to_closure", side_effect=run_to_closure), \
         patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
         patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(session, mode)), \
         patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"), \
         patch("snodo.infrastructure.worktree.teardown_task_worktree"), \
         patch("snodo.cli.commands.run_cmd._build_graph", return_value=(MagicMock(), None)), \
         patch("snodo.cli.commands.run_cmd._report_closure", return_value=0), \
         patch("snodo.cli.commands.run_cmd._should_auto_merge", return_value=False), \
         patch("snodo.cli.commands.run_cmd.provider_env", lambda _m: nullcontext()), \
         patch("httpx.post", posts):
        result = _retry_task(args, task_id, str(project), manager)

    assert result == 0
    assert seen == [1], "the retry's start message had not gone out before the first check"
    assert len(posts.calls) == 1
    assert posts.calls[0][1]["session_id"] == session.session_id


def test_sync_off_sends_no_message(project, _cloud):
    _cloud.return_value.load.return_value = _DISABLED_CONFIG
    posts = _Posts()

    assert _execute(project, posts) == 0

    assert posts.attempts == 0
    assert posts.calls == []


@pytest.mark.parametrize("run_kwargs", [{"mock": True}, {"coder": "mock"}])
def test_mock_run_sends_no_message(project, run_kwargs):
    posts = _Posts()

    assert _execute(project, posts, **run_kwargs) == 0

    assert posts.attempts == 0
    assert posts.calls == []


def test_session_recorded_as_mock_sends_no_message(project):
    from snodo.infrastructure.audit import AuditLog

    AuditLog(str(project / ".snodo" / "audit.log")).append_event(
        "task_usage", {"session_id": "sess_start", "coder": "mock"},
    )
    posts = _Posts()

    assert _execute(project, posts) == 0

    assert posts.attempts == 0
    assert posts.calls == []


def test_run_goes_on_when_sending_fails(project):
    posts = _Posts(fail=True)
    seen = []

    assert _execute(project, posts, seen_at_check=seen) == 0

    assert posts.attempts == 1
    assert seen == [0]
    state_file = project / ".snodo" / "tasks" / "task_start" / "state.json"
    assert json.loads(state_file.read_text())["status"] == "completed"
