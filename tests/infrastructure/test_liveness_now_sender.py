"""Tests for sending fast reports while Now is open (ADR 081)."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from snodo.infrastructure import cloud_lease, cloud_liveness
from snodo.infrastructure import liveness_now_sender as sender
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.cloud_sync import CloudSyncState


class FakeClock:
    """Manual clock: sleeps block until the test advances or wakes them."""

    def __init__(self, start: float = 1000.0) -> None:
        self._cv = threading.Condition()
        self._now = start
        self._waiting = False
        self._release = False
        self._closed = False
        self.sleeps: list[float] = []

    def time(self) -> float:
        with self._cv:
            return self._now

    def sleep(self, seconds: float) -> None:
        with self._cv:
            self.sleeps.append(seconds)
            self._waiting = True
            self._cv.notify_all()
            while not self._release and not self._closed:
                self._cv.wait(timeout=5.0)
            if self._closed:
                return
            self._release = False
            self._waiting = False

    def wait_until_sleeping(self, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        with self._cv:
            while not self._waiting and not self._closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError("sender never went to sleep")
                self._cv.wait(timeout=remaining)

    def advance(self, seconds: float) -> None:
        self.wait_until_sleeping()
        with self._cv:
            self._now += seconds
            self._release = True
            self._cv.notify_all()

    def wake(self) -> None:
        self.wait_until_sleeping()
        with self._cv:
            self._release = True
            self._cv.notify_all()

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._release = True
            self._cv.notify_all()


class FakeResponse:
    def __init__(self, status_code: int = 200, answer: Any = None) -> None:
        self.status_code = status_code
        self._answer = answer
        self.text = ""

    def json(self) -> Any:
        if isinstance(self._answer, BaseException):
            raise self._answer
        return self._answer


class FakeNetwork:
    """Records report POSTs and answers from a scripted queue."""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self.calls: list[dict[str, Any]] = []
        self.responses: list[Any] = []

    def __call__(self, url: str, **kwargs: Any) -> FakeResponse:
        with self._cv:
            self.calls.append({
                "url": url,
                "body": json.loads(kwargs["content"]),
                "headers": kwargs.get("headers", {}),
                "timeout": kwargs.get("timeout"),
            })
            response = self.responses.pop(0) if self.responses else FakeResponse(
                200, {"now": True},
            )
            self._cv.notify_all()
        if isinstance(response, BaseException):
            raise response
        return response

    def wait_for(self, count: int, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        with self._cv:
            while len(self.calls) < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"expected {count} posts, saw {len(self.calls)}",
                    )
                self._cv.wait(timeout=remaining)


class LeaseBox:
    """Mutable fake of the process-wide admission lease cache."""

    def __init__(self, lease: CloudLease) -> None:
        self.current: CloudLease | None = lease
        self.admission: CloudLease | None = lease
        self.invalidated: list[CloudLease] = []

    def get_current(self, session_id: str | None = None) -> CloudLease | None:
        return self.current

    def get_admission(self, *args: Any, **kwargs: Any) -> CloudLease | None:
        if self.admission is not None:
            self.current = self.admission
        return self.admission

    def invalidate(self, lease: CloudLease) -> None:
        self.invalidated.append(lease)
        if self.current is lease:
            self.current = None


class Harness:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.net = FakeNetwork()
        self.config: dict[str, Any] = {
            "cloud": {
                "sync_enabled": True,
                "api_key": "sndo_live_testkey",
                "api_url": "https://app.snodo.test",
            },
        }
        self.lease = CloudLease(
            "ls_test_lease",
            "tok_SECRET_TOKEN_DO_NOT_LOG",
            time.time() + 36000,
            interface_version=15,
        )
        self.leases = LeaseBox(self.lease)


@pytest.fixture
def harness(monkeypatch):
    import snodo.config as config_module

    h = Harness()
    sender.reset_now_sender()
    monkeypatch.setattr(sender, "time", h.clock)
    monkeypatch.setattr(sender.httpx, "post", h.net)

    class ConfigManager:
        def load(self) -> dict[str, Any]:
            return h.config

    monkeypatch.setattr(config_module, "ConfigManager", ConfigManager)
    monkeypatch.setattr(
        cloud_lease, "get_current_lease", h.leases.get_current,
    )
    monkeypatch.setattr(
        cloud_lease, "get_admission_lease", h.leases.get_admission,
    )
    monkeypatch.setattr(cloud_lease, "invalidate_lease", h.leases.invalidate)
    yield h
    sender.reset_now_sender()
    h.clock.close()


def _write_running_call(project: Path, at: float) -> None:
    job = project / ".snodo" / "jobs" / "j_run"
    job.mkdir(parents=True, exist_ok=True)
    (job / "state.json").write_text(json.dumps({
        "status": "running",
        "started_at": at - 60,
    }), encoding="utf-8")
    (job / "inflight.json").write_text(json.dumps({
        "call_live": {
            "role": "coder",
            "model": "model-a",
            "task_ref": "2.1",
            "started_at": at - 5,
        },
    }), encoding="utf-8")


def _finish_job(project: Path) -> None:
    job = project / ".snodo" / "jobs" / "j_run"
    (job / "state.json").write_text(
        json.dumps({"status": "completed", "started_at": 1.0}),
        encoding="utf-8",
    )


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.001)
    return predicate()


def _lock_is_free(session_id: str) -> bool:
    handle = sender._try_acquire_lock(session_id)
    if handle is None:
        return False
    sender._release_lock(handle)
    return True


def test_starts_with_flag_and_three_reports_ten_seconds_apart(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [
        FakeResponse(200, {"now": True}),
        FakeResponse(200, {"now": True}),
        FakeResponse(200, {"now": True}),
    ]

    sender.handle_snapshot_answer(
        "sess_1", str(project), {"now": True}, running=True,
    )
    harness.net.wait_for(1)
    first = harness.net.calls[0]
    assert first["url"] == "https://app.snodo.test/i/ls_test_lease"
    assert first["headers"]["Authorization"] == (
        "Bearer tok_SECRET_TOKEN_DO_NOT_LOG"
    )
    assert first["headers"]["Content-Type"] == "application/json"
    assert first["timeout"] == 10.0
    assert first["body"]["report"] == "now"
    assert first["body"]["session_id"] == "sess_1"
    assert [call["id"] for call in first["body"]["calls"]] == ["call_live"]

    harness.clock.advance(10)
    harness.net.wait_for(2)
    harness.clock.advance(10)
    harness.net.wait_for(3)

    assert len(harness.net.calls) == 3
    times = [
        datetime.fromisoformat(item["body"]["snapshot_at"]).timestamp()
        for item in harness.net.calls
    ]
    assert [round(b - a) for a, b in zip(times, times[1:])] == [10, 10]

    state = sender._sessions["sess_1"]
    assert state.thread is not None
    assert state.thread.daemon is True


def test_every_seconds_20_sets_twenty_second_interval(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [
        FakeResponse(200, {"now": True, "every_seconds": 20}),
        FakeResponse(200, {"now": True, "every_seconds": 20}),
        FakeResponse(200, {"now": True, "every_seconds": 20}),
    ]

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    harness.clock.wait_until_sleeping()
    harness.clock.advance(10)
    harness.clock.wait_until_sleeping()
    assert len(harness.net.calls) == 1
    harness.clock.advance(10)
    harness.net.wait_for(2)
    times = [
        datetime.fromisoformat(item["body"]["snapshot_at"]).timestamp()
        for item in harness.net.calls
    ]
    assert round(times[1] - times[0]) == 20


def test_three_answers_without_flag_stop_sending(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [
        FakeResponse(200, {"now": True}),
        FakeResponse(200, {}),
        FakeResponse(200, {}),
        FakeResponse(200, {}),
    ]
    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    harness.clock.advance(10)
    harness.net.wait_for(2)
    harness.clock.advance(10)
    harness.net.wait_for(3)
    harness.clock.advance(10)
    harness.net.wait_for(4)

    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert len(harness.net.calls) == 4


def test_nothing_running_sends_one_last_empty_report_then_stops(
    harness, tmp_path,
):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [FakeResponse(200, {"now": True})]

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    harness.clock.wait_until_sleeping()
    assert harness.net.calls[0]["body"]["calls"]

    _finish_job(project)
    sender.handle_snapshot_answer(
        "sess_1", str(project), {"now": True}, running=False,
    )
    harness.clock.wake()
    harness.net.wait_for(2)
    last = harness.net.calls[1]["body"]
    assert last["calls"] == []
    assert last["recons"] == []
    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert len(harness.net.calls) == 2


def test_interface_14_lease_sends_nothing(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.leases.current = CloudLease(
        "ls_test_lease", "tok", time.time() + 36000,
        interface_version=14,
    )
    harness.leases.admission = harness.leases.current

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert harness.net.calls == []


def test_sync_disabled_between_reports_ends_sending(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [FakeResponse(200, {"now": True})]

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    harness.clock.wait_until_sleeping()
    harness.config["cloud"]["sync_enabled"] = False
    harness.clock.advance(10)
    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert len(harness.net.calls) == 1


def test_refused_session_sends_nothing(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    CloudSyncState().record_refusal(
        "sess_1", reason="forbidden", status_code=403,
    )

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert harness.net.calls == []


def test_mock_delivery_skip_sends_nothing(harness, tmp_path, monkeypatch):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    monkeypatch.setattr(
        cloud_liveness, "_delivery_skip_reason",
        lambda root, session_id, **kwargs: "mock coder run",
    )

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert harness.net.calls == []


def test_second_sender_with_lock_taken_sends_nothing(harness, tmp_path):
    import fcntl

    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    path = sender._lock_path("sess_1")
    path.parent.mkdir(parents=True, exist_ok=True)
    held = open(path, "a", encoding="utf-8")
    fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
        state = sender._sessions["sess_1"]
        assert state.thread is None
        assert harness.net.calls == []
    finally:
        fcntl.flock(held.fileno(), fcntl.LOCK_UN)
        held.close()


def test_lock_is_free_after_first_sender_ends(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    assert not _lock_is_free("sess_1")

    harness.clock.wait_until_sleeping()
    sender.handle_snapshot_answer(
        "sess_1", str(project), {"now": True}, running=False,
    )
    harness.clock.wake()
    harness.net.wait_for(2)
    assert _wait_until(lambda: _lock_is_free("sess_1"))


def test_401_renews_lease_once_then_succeeds(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    renewed = CloudLease(
        "ls_renewed", "tok_RENEWED_SECRET", time.time() + 36000,
        interface_version=15,
    )
    harness.leases.admission = renewed
    harness.net.responses = [
        FakeResponse(401, {}),
        FakeResponse(200, {"now": True}),
    ]

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(2)

    assert harness.leases.invalidated == [harness.lease]
    assert harness.net.calls[0]["url"].endswith("/i/ls_test_lease")
    assert harness.net.calls[1]["url"].endswith("/i/ls_renewed")
    assert harness.net.calls[1]["headers"]["Authorization"] == (
        "Bearer tok_RENEWED_SECRET"
    )
    assert harness.net.calls[0]["body"] == harness.net.calls[1]["body"]
    harness.clock.wait_until_sleeping()
    assert sender._sessions["sess_1"].rhythm.misses == 0


def test_404_stops_for_good_without_refusing_session(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [FakeResponse(404, {})]

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    assert _wait_until(lambda: _lock_is_free("sess_1"))
    assert len(harness.net.calls) == 1
    assert CloudSyncState().is_refused("sess_1") is False

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    assert len(harness.net.calls) == 1


def test_429_skips_one_report_and_keeps_the_interval(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [
        FakeResponse(429, {}),
        FakeResponse(200, {"now": True}),
    ]

    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    harness.clock.advance(10)
    harness.net.wait_for(2)
    assert len(harness.net.calls) == 2
    assert sender._sessions["sess_1"].rhythm.misses == 0


def test_timeout_is_dropped_without_retry_or_failed_push(
    harness, tmp_path, caplog,
):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    state = CloudSyncState()
    state.record_liveness_push("sess_1", error="existing failure")
    before = state.get_summary().get("sess_1")
    harness.net.responses = [httpx.ReadTimeout("timed out")]

    with caplog.at_level(logging.DEBUG):
        sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
        harness.net.wait_for(1)
        harness.clock.wait_until_sleeping()

    assert len(harness.net.calls) == 1
    after = CloudSyncState().get_summary().get("sess_1")
    assert after == before
    assert CloudSyncState().is_refused("sess_1") is False
    assert sender._sessions["sess_1"].rhythm.misses == 1
    assert "tok_SECRET_TOKEN_DO_NOT_LOG" not in caplog.text
    debug_lines = [
        record for record in caplog.records if record.levelno == logging.DEBUG
    ]
    assert len(debug_lines) == 1


def test_no_token_in_log_for_http_failures(harness, tmp_path, caplog):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    harness.net.responses = [FakeResponse(500, {})]

    with caplog.at_level(logging.DEBUG):
        sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
        harness.net.wait_for(1)
        harness.clock.wait_until_sleeping()

    assert "tok_SECRET_TOKEN_DO_NOT_LOG" not in caplog.text


def test_reset_stops_sending_and_forgets_state(harness, tmp_path):
    project = tmp_path / "project"
    _write_running_call(project, harness.clock.time())
    sender.handle_snapshot_answer("sess_1", str(project), {"now": True})
    harness.net.wait_for(1)
    harness.clock.wait_until_sleeping()

    sender.reset_now_sender()
    assert sender._sessions == {}
    assert _lock_is_free("sess_1")
    harness.clock.wake()
    assert len(harness.net.calls) == 1
