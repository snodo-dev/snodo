"""Coalesced background push of a project's pending audit events."""

import json
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from snodo.infrastructure import cloud_sync
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.session import SessionManager


def _config(enabled: bool = True, api_key: str = "sndo_live_test") -> dict:
    return {
        "cloud": {
            "sync_enabled": enabled,
            "api_key": api_key,
            "api_url": "https://api.example.com",
        },
    }


def _project(tmp_path: Path, name: str = "project") -> Path:
    root = tmp_path / name
    (root / ".snodo").mkdir(parents=True)
    (root / ".snodo" / "project.json").write_text(json.dumps({
        "id": f"local:{name}",
        "project.id": f"local:{name}",
        "scope": "override",
    }))
    return root


def _session(
    project_root: Path,
    session_id: str,
    *,
    coder: str = "litellm",
) -> None:
    home = Path(cloud_sync.resolve_home())
    mgr = SessionManager(sessions_dir=home / "sessions")
    mgr.create_session("producer", str(project_root), session_id=session_id)
    audit = AuditLog(
        str(project_root / ".snodo" / "audit.log"),
        project_id=json.loads(
            (project_root / ".snodo" / "project.json").read_text()
        )["id"],
    )
    audit.append_event("task_complete", {
        "session_id": session_id,
        "task_ref": f"task-{session_id}",
        "usage": [{"role": "coder", "coder": coder}],
    })


def _wait_for(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for background push pass")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    cloud_sync._pending_syncs.clear()
    cloud_sync._active_push_passes.clear()
    yield
    cloud_sync._pending_syncs.clear()
    cloud_sync._active_push_passes.clear()


def test_two_sessions_each_get_one_sync_call_per_pass_and_new_pass_starts(tmp_path):
    project = _project(tmp_path)
    _session(project, "sess_one")
    _session(project, "sess_two")
    calls: list[str] = []

    def fake_sync(session_id, project_root, audit_log, api_key, api_url, **kwargs):
        calls.append(session_id)
        return {"synced": 1, "failed": False, "pending": 0}

    with patch.object(cloud_sync.CloudSyncDispatcher, "sync", side_effect=fake_sync):
        assert cloud_sync.push_pending_events(str(project), _config()) is None
        _wait_for(lambda: not cloud_sync._pending_syncs)
        assert sorted(calls) == ["sess_one", "sess_two"]

        calls.clear()
        assert cloud_sync.push_pending_events(str(project), _config()) is None
        _wait_for(lambda: not cloud_sync._pending_syncs)
        assert sorted(calls) == ["sess_one", "sess_two"]


def test_second_call_while_pass_running_starts_no_second_pass(tmp_path):
    project = _project(tmp_path)
    _session(project, "sess_one")
    entered = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def fake_sync(session_id, project_root, audit_log, api_key, api_url, **kwargs):
        calls.append(session_id)
        entered.set()
        assert release.wait(2)
        return {"synced": 1, "failed": False, "pending": 0}

    with patch.object(cloud_sync.CloudSyncDispatcher, "sync", side_effect=fake_sync):
        cloud_sync.push_pending_events(str(project), _config())
        assert entered.wait(2)
        cloud_sync.push_pending_events(str(project), _config())
        assert calls == ["sess_one"]

        release.set()
        _wait_for(lambda: not cloud_sync._pending_syncs)
        assert calls == ["sess_one"]

        cloud_sync.push_pending_events(str(project), _config())
        _wait_for(lambda: not cloud_sync._pending_syncs)
        assert calls == ["sess_one", "sess_one"]


@pytest.mark.parametrize("failure", [
    {"synced": 0, "failed": True, "refused": True, "pending": 1},
    {"synced": 0, "failed": True, "unsupported": True, "pending": 1},
])
def test_refused_or_unsupported_session_does_not_block_the_other_session(tmp_path, failure):
    project = _project(tmp_path)
    _session(project, "sess_bad")
    _session(project, "sess_good")
    calls: list[str] = []

    def fake_sync(session_id, project_root, audit_log, api_key, api_url, **kwargs):
        calls.append(session_id)
        if session_id == "sess_bad":
            return dict(failure)
        return {"synced": 1, "failed": False, "pending": 0}

    with patch.object(cloud_sync.CloudSyncDispatcher, "sync", side_effect=fake_sync):
        cloud_sync.push_pending_events(str(project), _config())
        _wait_for(lambda: not cloud_sync._pending_syncs)

    assert calls.count("sess_bad") == 1
    assert calls.count("sess_good") == 1


def _assert_no_work(project: Path, config: dict, capsys) -> None:
    with patch.object(cloud_sync.threading, "Thread") as thread_cls, patch.object(
        cloud_sync.CloudSyncDispatcher, "sync",
    ) as dispatch:
        cloud_sync.push_pending_events(str(project), config)
    thread_cls.assert_not_called()
    dispatch.assert_not_called()
    assert capsys.readouterr().err == ""
    assert cloud_sync._pending_syncs == []
    assert cloud_sync._active_push_passes == set()


def test_disabled_sync_is_quiet_and_starts_nothing(tmp_path, capsys):
    project = _project(tmp_path)
    _session(project, "sess_one")
    _assert_no_work(project, _config(enabled=False), capsys)


def test_missing_credential_is_quiet_and_starts_nothing(tmp_path, capsys):
    project = _project(tmp_path)
    _session(project, "sess_one")
    _assert_no_work(project, _config(api_key=""), capsys)

    (tmp_path / "home" / "sessions").mkdir(parents=True, exist_ok=True)
    with patch.object(cloud_sync, "_should_sync", return_value=True), patch(
        "snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential",
        return_value=(None, False),
    ):
        _assert_no_work(project, _config(), capsys)


def test_skipped_delivery_is_quiet_and_starts_nothing(tmp_path, capsys):
    project = _project(tmp_path)
    _session(project, "sess_one")
    with patch.object(
        cloud_sync, "cloud_delivery_skip_reason", return_value="mock coder run",
    ):
        _assert_no_work(project, _config(), capsys)


def test_dispatcher_exception_does_not_escape(tmp_path):
    project = _project(tmp_path)
    _session(project, "sess_one")

    def boom(*args, **kwargs):
        raise RuntimeError("dispatcher exploded")

    with patch.object(cloud_sync.CloudSyncDispatcher, "sync", side_effect=boom):
        assert cloud_sync.push_pending_events(str(project), _config()) is None
        _wait_for(lambda: not cloud_sync._pending_syncs)
    assert cloud_sync._pending_syncs == []
    assert cloud_sync._active_push_passes == set()


def test_completed_passes_leave_no_finished_registry_entries(tmp_path):
    project = _project(tmp_path)
    _session(project, "sess_one")

    def fake_sync(*args, **kwargs):
        return {"synced": 1, "failed": False, "pending": 0}

    with patch.object(cloud_sync.CloudSyncDispatcher, "sync", side_effect=fake_sync):
        for _ in range(3):
            cloud_sync.push_pending_events(str(project), _config())
            _wait_for(lambda: not cloud_sync._pending_syncs)

    assert cloud_sync._pending_syncs == []
    assert cloud_sync._active_push_passes == set()
