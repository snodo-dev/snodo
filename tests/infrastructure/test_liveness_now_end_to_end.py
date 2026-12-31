"""End-to-end hand-over from a snapshot answer to fast reports (ADR 081).

A small local HTTP server stands in for the cloud: it mints the lease,
answers ordinary snapshots and fast reports, and records every request.
Short intervals are set by the test so the real sender thread runs quickly.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from snodo.infrastructure import cloud_lease, cloud_liveness
from snodo.infrastructure import liveness_now_rhythm as rhythm
from snodo.infrastructure import liveness_now_sender as sender
from snodo.infrastructure.cloud_sync import CloudSyncState

SESSION_ID = "sess_now_e2e"
JOB_ID = "j_run"
FAST_INTERVAL = 0.05


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class Cloud:
    """A local HTTP cloud with scripted snapshot and fast-report answers."""

    def __init__(self, interface_version: int = 15) -> None:
        self.interface_version = interface_version
        self.lock = threading.Lock()
        self.snapshots: list[dict] = []
        self.fast_reports: list[dict] = []
        self.snapshot_answers: deque = deque()
        self.fast_answers: deque = deque()
        self.default_snapshot_answer = (
            200, b'{"accepted": true, "now": false}', "application/json",
        )
        self.default_fast_answer = (
            200, b'{"now": true}', "application/json",
        )
        self.fast_response_gate: threading.Event | None = None
        self.fast_response_held = threading.Event()
        self.server = None
        self.thread = None

    def start(self) -> None:
        cloud = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802 — stdlib handler name
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = None
                is_fast = False
                if self.path == "/m":
                    answer = {
                        "jti": "ls_e2e",
                        "token": "tok_e2e",
                        "expires_in": 3600,
                        "interface_version": cloud.interface_version,
                    }
                    payload = json.dumps(answer).encode("utf-8")
                    status, content_type = 200, "application/json"
                else:
                    record = {
                        "path": self.path,
                        "body": body,
                        "authorization": self.headers.get("Authorization"),
                    }
                    is_fast = isinstance(body, dict) and body.get("report") == "now"
                    with cloud.lock:
                        if is_fast:
                            cloud.fast_reports.append(record)
                            answer = (
                                cloud.fast_answers.popleft()
                                if cloud.fast_answers
                                else cloud.default_fast_answer
                            )
                        else:
                            cloud.snapshots.append(record)
                            answer = (
                                cloud.snapshot_answers.popleft()
                                if cloud.snapshot_answers
                                else cloud.default_snapshot_answer
                            )
                    status, payload, content_type = answer
                if is_fast and cloud.fast_response_gate is not None:
                    gate = cloud.fast_response_gate
                    cloud.fast_response_held.set()
                    gate.wait(timeout=10.0)
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="test-now-cloud",
            daemon=True,
        )
        self.thread.start()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2.0)
            self.thread = None


@pytest.fixture
def cloud_factory(tmp_path, monkeypatch):
    """A project in an isolated SNODO_HOME and a local cloud server factory."""
    home = tmp_path / "home"
    project = tmp_path / "project"
    monkeypatch.setenv("SNODO_HOME", str(home))
    monkeypatch.setattr(rhythm, "DEFAULT_INTERVAL_SECONDS", FAST_INTERVAL)
    monkeypatch.setattr(rhythm, "MIN_INTERVAL_SECONDS", FAST_INTERVAL)
    sender.reset_now_sender()
    cloud_liveness.reset_liveness_state()
    cloud_lease.reset_admission_state()

    def make(
        *, interface_version: int = 15, snapshot_interval: float = 60.0,
    ) -> tuple[Cloud, Path]:
        cloud = Cloud(interface_version)
        cloud.start()
        _write_json(home / "config.yml", {
            "cloud": {
                "sync_enabled": True,
                "api_key": "sndo_live_testkey",
                "api_url": cloud.base_url,
                "liveness_url": cloud.base_url,
                "lease_url": cloud.base_url,
                "liveness_interval_seconds": snapshot_interval,
            },
        })
        _write_json(home / "sessions" / f"{SESSION_ID}.json", {
            "session_id": SESSION_ID,
            "project_id": "local:test123",
            "created_at": "2026-12-29T10:00:00+00:00",
        })
        _write_json(project / ".snodo" / "project.json", {
            "project.id": "local:test123", "scope": "local",
        })
        cloud_liveness.reset_liveness_state()
        cloud_lease.reset_admission_state()
        return cloud, project

    created: list[Cloud] = []

    def tracked(**kwargs) -> tuple[Cloud, Path]:
        cloud, project = make(**kwargs)
        created.append(cloud)
        return cloud, project

    yield tracked
    sender.reset_now_sender()
    cloud_liveness.wait_for_pushes(timeout=1.0)
    cloud_liveness.reset_liveness_state()
    cloud_lease.reset_admission_state()
    for cloud in created:
        cloud.stop()


def _write_running_job(project: Path) -> None:
    job = project / ".snodo" / "jobs" / JOB_ID
    _write_json(job / "state.json", {
        "status": "running",
        "started_at": time.time() - 60,
        "pid": 999_999_999,
    })
    _write_json(job / "inflight.json", {
        "call_live": {
            "role": "coder",
            "model": "model-a",
            "task_ref": "2.1",
            "started_at": time.time() - 5,
        },
    })


def _finish_job(project: Path) -> None:
    _write_json(project / ".snodo" / "jobs" / JOB_ID / "state.json", {
        "status": "completed", "started_at": time.time() - 60,
    })


def _wait_until(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def _sender_stopped() -> bool:
    with sender._lock:
        state = sender._sessions.get(SESSION_ID)
        return state is None or state.thread is None or not state.thread.is_alive()


def test_now_answer_starts_fast_reports_at_the_same_address(cloud_factory):
    cloud, project = cloud_factory()
    cloud.default_snapshot_answer = (
        200, b'{"accepted": true, "now": true}', "application/json",
    )
    _write_running_job(project)

    assert cloud_liveness.request_liveness_push(SESSION_ID, str(project))

    assert _wait_until(
        lambda: cloud.snapshots and len(cloud.fast_reports) >= 2,
    )
    snapshot = cloud.snapshots[0]
    fast = cloud.fast_reports[0]
    assert fast["path"] == snapshot["path"] == "/i/ls_e2e"
    assert fast["authorization"] == snapshot["authorization"] == "Bearer tok_e2e"
    assert fast["body"]["report"] == "now"
    assert fast["body"]["session_id"] == SESSION_ID
    assert [call["id"] for call in fast["body"]["calls"]] == ["call_live"]
    assert fast["body"]["calls"][0]["role"] == "coder"
    assert fast["body"]["calls"][0]["task_ref"] == "2.1"


def test_flag_off_stops_fast_reports_at_the_third_answer(cloud_factory):
    cloud, project = cloud_factory()
    cloud.default_snapshot_answer = (
        200, b'{"accepted": true, "now": true}', "application/json",
    )
    cloud.default_fast_answer = (
        200, b'{"now": false}', "application/json",
    )
    _write_running_job(project)

    assert cloud_liveness.request_liveness_push(SESSION_ID, str(project))
    assert _wait_until(lambda: len(cloud.fast_reports) == 3)
    assert _wait_until(_sender_stopped)
    time.sleep(3 * FAST_INTERVAL)

    assert len(cloud.fast_reports) == 3
    state = sender._sessions[SESSION_ID]
    assert state.rhythm.active is False
    assert state.rhythm.misses == 3


@pytest.mark.parametrize("answer_body", [b"<html>ok</html>", b"[]", b"null"])
def test_answer_without_a_json_object_counts_as_without_the_flag(
    cloud_factory, answer_body,
):
    cloud, project = cloud_factory()
    cloud.default_snapshot_answer = (200, answer_body, "text/plain")
    _write_running_job(project)

    assert cloud_liveness.request_liveness_push(SESSION_ID, str(project))
    assert _wait_until(lambda: SESSION_ID in sender._sessions)

    assert len(cloud.snapshots) == 1
    assert cloud.fast_reports == []
    assert CloudSyncState().is_refused(SESSION_ID) is False
    state = sender._sessions[SESSION_ID]
    assert state.rhythm.active is False
    assert state.rhythm.misses == 1


def test_interface_14_never_reads_the_answer_or_sends_fast_reports(cloud_factory):
    cloud, project = cloud_factory(interface_version=14, snapshot_interval=0.05)
    cloud.default_snapshot_answer = (
        200, b'{"accepted": true, "now": true}', "application/json",
    )
    _write_running_job(project)

    assert cloud_liveness.request_liveness_push(SESSION_ID, str(project))
    assert _wait_until(lambda: len(cloud.snapshots) >= 2)

    assert cloud.fast_reports == []
    assert sender._sessions == {}
    cloud_liveness.reset_liveness_state()


def test_ended_run_gets_a_last_snapshot_and_fast_reports_stop(cloud_factory):
    cloud, project = cloud_factory()
    cloud.default_snapshot_answer = (
        200, b'{"accepted": true, "now": true}', "application/json",
    )
    cloud.default_fast_answer = (
        200, b'{"now": true}', "application/json",
    )
    _write_running_job(project)
    _write_json(project / ".snodo" / "plans" / "wave1" / "status.json", {
        "tasks": {"1.1": "completed"},
    })

    assert cloud_liveness.request_liveness_push(SESSION_ID, str(project))
    assert _wait_until(
        lambda: cloud.snapshots and cloud.fast_reports
        and cloud.fast_reports[0]["body"]["calls"],
    )
    cloud_liveness.wait_for_pushes(timeout=10.0)

    _finish_job(project)
    assert cloud_liveness.request_liveness_push(
        SESSION_ID, str(project), force=True,
    )
    assert _wait_until(
        lambda: len(cloud.snapshots) == 2
        and len(cloud.fast_reports) >= 2
        and cloud.fast_reports[-1]["body"]["calls"] == [],
    )
    assert _wait_until(_sender_stopped)

    last = cloud.fast_reports[-1]["body"]
    assert last["calls"] == []
    assert last["recons"] == []
    counts = (len(cloud.snapshots), len(cloud.fast_reports))
    time.sleep(4 * FAST_INTERVAL)
    assert (len(cloud.snapshots), len(cloud.fast_reports)) == counts


def test_ended_run_keeps_its_last_report_when_a_fast_answer_is_held(
    cloud_factory,
):
    cloud, project = cloud_factory()
    cloud.default_snapshot_answer = (
        200, b'{"accepted": true, "now": true}', "application/json",
    )
    cloud.default_fast_answer = (
        200, b'{"now": true}', "application/json",
    )
    _write_running_job(project)
    _write_json(project / ".snodo" / "plans" / "wave1" / "status.json", {
        "tasks": {"1.1": "completed"},
    })
    gate = threading.Event()
    try:
        assert cloud_liveness.request_liveness_push(SESSION_ID, str(project))
        assert _wait_until(
            lambda: cloud.snapshots and cloud.fast_reports
            and cloud.fast_reports[0]["body"]["calls"],
        )
        cloud.fast_response_gate = gate

        # Hold one fast-report answer built while the call was still running.
        assert _wait_until(cloud.fast_response_held.is_set)
        assert cloud.fast_reports[-1]["body"]["calls"]

        _finish_job(project)
        assert cloud_liveness.request_liveness_push(
            SESSION_ID, str(project), force=True,
        )
        assert _wait_until(lambda: len(cloud.snapshots) == 2)
        cloud_liveness.wait_for_pushes(timeout=10.0)

        # The ended-run snapshot is now recorded; release the older answer.
        cloud.fast_response_gate = None
        gate.set()
        assert _wait_until(
            lambda: _sender_stopped()
            and cloud.fast_reports[-1]["body"]["calls"] == [],
        )
    finally:
        cloud.fast_response_gate = None
        gate.set()
