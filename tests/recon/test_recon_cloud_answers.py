"""Tests for recon answers on the recon_completed audit event."""

import hashlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import snodo.recon as recon_module
from snodo.infrastructure import cloud_lease, cloud_live_answers, cloud_sync
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.recon import ReconManager, cloud_answers


def _set_lease(monkeypatch, version):
    lease = CloudLease(
        jti="jti", token="tok", expires_at=9e12, interface_version=version,
    )
    monkeypatch.setattr(cloud_lease, "get_current_lease", lambda session_id=None: lease)


def _no_lease(monkeypatch):
    monkeypatch.setattr(cloud_lease, "get_current_lease", lambda session_id=None: None)


def _enable_sync(monkeypatch, enabled=True):
    config = {
        "cloud": {
            "sync_enabled": enabled,
            "api_key": "secret",
            "liveness_url": "https://live.test",
        },
    }
    monkeypatch.setattr("snodo.config.ConfigManager.load", lambda self: config)


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "myproject"
    (root / ".snodo").mkdir(parents=True)
    monkeypatch.setattr(recon_module, "_threads", [])
    monkeypatch.setattr(ReconManager, "_run_recon", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        recon_module, "_audit_log_for_project",
        lambda root: AuditLog(str(Path(root) / ".snodo" / "audit.log")),
    )
    monkeypatch.setattr(recon_module, "_active_session_id", lambda _root: "sess_recon")
    monkeypatch.setattr(cloud_live_answers, "resolve_home", lambda: tmp_path / "home")
    monkeypatch.setattr(cloud_live_answers, "_in_flight", set())
    monkeypatch.setattr(cloud_live_answers, "_retry_at", {})
    monkeypatch.setattr(cloud_live_answers, "_threads", [])
    monkeypatch.setattr(cloud_live_answers, "_uploaded_cache", {})
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    monkeypatch.setattr(
        cloud_sync.CloudSyncDispatcher, "sync",
        lambda *args, **kwargs: {"synced": 0, "failed": False, "pending": 0},
    )
    return str(root)


def _state():
    return {
        "recon_id": "rec_test",
        "status": "complete",
        "agents": [["model-a"], ["model-b"], ["model-c"]],
        "created_at": 1.0,
        "completed_at": 2.0,
    }


def _record_uploads(monkeypatch):
    calls = []

    def put(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(cloud_live_answers.httpx, "put", put)
    return calls


def _last_event(project):
    return AuditLog(str(Path(project) / ".snodo" / "audit.log")).get_history()[-1]


def test_two_answers_and_one_failed_agent_under_version_14_lease(project, monkeypatch):
    _enable_sync(monkeypatch)
    _set_lease(monkeypatch, 14)
    calls = _record_uploads(monkeypatch)
    results = [
        {"agent": "b", "lane": 1, "model": "model-b", "result": "second answer", "error": None},
        {"agent": "a", "lane": 0, "model": "model-a", "result": "first answer", "error": None},
        {"agent": "c", "lane": 2, "model": "model-c", "result": "partial text", "error": "provider failed"},
    ]
    manager = ReconManager(project)

    manager._append_completion_event(_state(), results)
    cloud_live_answers.wait_for_uploads(timeout=2)

    event = _last_event(project)
    first_hash = hashlib.sha256(b"first answer").hexdigest()
    second_hash = hashlib.sha256(b"second answer").hexdigest()
    assert event.event_type == "recon_completed"
    assert event.data["answers"] == [
        {"lane": 0, "model": "model-a", "answer_hash": first_hash},
        {"lane": 1, "model": "model-b", "answer_hash": second_hash},
        {"lane": 2, "model": "model-c", "answer_hash": None},
    ]
    urls = [url for url, _ in calls]
    bodies = {kwargs["content"] for _, kwargs in calls}
    assert set(urls) == {
        f"https://live.test/v1/live/answers/{first_hash}",
        f"https://live.test/v1/live/answers/{second_hash}",
    }
    assert bodies == {b"first answer", b"second answer"}


@pytest.mark.parametrize("case", ["version_13", "no_lease", "sync_off"])
def test_event_has_no_answers_and_uploads_nothing_outside_the_contract(
    project, monkeypatch, case,
):
    if case == "version_13":
        _enable_sync(monkeypatch, True)
        _set_lease(monkeypatch, 13)
    elif case == "no_lease":
        _enable_sync(monkeypatch, True)
        _no_lease(monkeypatch)
    else:
        _enable_sync(monkeypatch, False)
        _set_lease(monkeypatch, 14)
    monkeypatch.setattr(
        cloud_answers, "schedule_upload",
        lambda *args, **kwargs: pytest.fail("answer uploaded"),
    )
    results = [
        {"agent": "a", "lane": 0, "model": "model-a", "result": "answer", "error": None},
    ]
    manager = ReconManager(project)

    manager._append_completion_event(_state(), results)

    event = _last_event(project)
    assert "answers" not in event.data
    assert set(event.data) == {
        "recon_id", "status", "succeeded_agents", "failed_agents",
        "duration", "completed_at", "summary", "usage",
    }


def test_answer_text_is_not_written_to_the_audit_log(project, monkeypatch):
    _enable_sync(monkeypatch)
    _set_lease(monkeypatch, 14)
    _record_uploads(monkeypatch)
    secret_tail = "UNIQUE-ANSWER-TAIL-MARKER"
    answer = "answer body " * 200 + secret_tail
    results = [
        {"agent": "a", "lane": 0, "model": "model-a", "result": answer, "error": None},
    ]
    manager = ReconManager(project)

    manager._append_completion_event(_state(), results)
    cloud_live_answers.wait_for_uploads(timeout=2)

    event = _last_event(project)
    assert set(event.data["answers"][0]) == {"lane", "model", "answer_hash"}
    assert answer not in json.dumps(event.data["answers"])
    log_text = (Path(project) / ".snodo" / "audit.log").read_text(encoding="utf-8")
    assert secret_tail not in log_text
    assert answer not in log_text


@pytest.mark.parametrize("mode", ["http_error", "schedule_error"])
def test_failing_upload_never_fails_the_recon_or_event(project, monkeypatch, mode):
    _enable_sync(monkeypatch)
    _set_lease(monkeypatch, 14)
    if mode == "http_error":
        def failing_put(*args, **kwargs):
            raise RuntimeError("network down")
        monkeypatch.setattr(cloud_live_answers.httpx, "put", failing_put)
    else:
        monkeypatch.setattr(
            cloud_answers, "schedule_upload",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("upload failed")),
        )
    results = [
        {"agent": "a", "lane": 0, "model": "model-a", "result": "answer", "error": None},
    ]
    manager = ReconManager(project)

    manager._append_completion_event(_state(), results)
    cloud_live_answers.wait_for_uploads(timeout=2)

    event = _last_event(project)
    assert event.event_type == "recon_completed"
    assert "answers" in event.data
    if mode == "http_error":
        assert event.data["answers"][0]["answer_hash"] == hashlib.sha256(b"answer").hexdigest()
    else:
        assert event.data["answers"][0]["answer_hash"] is None


def test_bounded_wait_and_shutdown_waits_for_uploads(project, monkeypatch):
    _enable_sync(monkeypatch)
    _set_lease(monkeypatch, 14)
    release = threading.Event()
    entered = threading.Event()

    def blocked(digest, text, base_url, api_key):
        entered.set()
        release.wait(timeout=2)

    monkeypatch.setattr(cloud_live_answers, "_upload", blocked)
    results = [
        {"agent": "a", "lane": 0, "model": "model-a", "result": "answer", "error": None},
    ]
    manager = ReconManager(project)
    manager._append_completion_event(_state(), results)
    assert entered.wait(timeout=1)

    started = time.monotonic()
    cloud_answers.wait_for_uploads(timeout=0.05)
    elapsed = time.monotonic() - started
    assert elapsed >= 0.04
    assert elapsed < 0.5

    waits = []
    monkeypatch.setattr(cloud_answers, "wait_for_uploads", lambda *a, **k: waits.append(True))
    manager.shutdown(timeout=0.01)
    assert waits == [True]
    release.set()
    cloud_live_answers.wait_for_uploads(timeout=2)
    assert not cloud_live_answers._in_flight


def test_declared_local_fields_include_answers():
    from snodo.infrastructure.audit import _LOCAL_EVENT_DATA_KEYS

    assert "answers" in _LOCAL_EVENT_DATA_KEYS["recon_completed"]
