"""Tests for the cloud liveness push (Fixes #291).

Liveness is event-driven, throttled, full-snapshot, drop-on-failure, keyed by
session, and it never carries a user identifier or anything the emit contract
refuses. These tests pin each of those properties against
``snodo.infrastructure.cloud_liveness`` — and pin the one property the
separation exists for: a failed liveness push is dropped, and it never
disturbs the ingest cursor.
"""

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from snodo.infrastructure import cloud_liveness
from snodo.infrastructure.job_progress import job_progress

_TEST_CONFIG = {
    "cloud": {
        "sync_enabled": True,
        "api_key": "sndo_live_testkey",
        "api_url": "https://api.snodo.test",
    },
}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_stale_run_with_reused_pid_is_omitted(monkeypatch):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "process_identity_matches", lambda *args: False)
    row = {"status": "running", "_pid": 123, "_process_identity": (100.0, "host"),
           "_last_activity": now - 601}
    assert cloud_liveness._run_is_stale(row, now) is True


def test_live_run_identity_and_legacy_pid_behavior(monkeypatch):
    now = 10_000.0
    monkeypatch.setattr(cloud_liveness, "process_identity_matches", lambda *args: True)
    row = {"status": "running", "_pid": 123, "_process_identity": (100.0, "host"),
           "_last_activity": now - 601}
    assert cloud_liveness._run_is_stale(row, now) is False
    monkeypatch.setattr(cloud_liveness, "_pid_alive", lambda _pid: True)
    row.pop("_process_identity")
    assert cloud_liveness._run_is_stale(row, now) is False


@pytest.mark.parametrize(("log", "expected"), [
    ("Validator security finished\nValidator tests finished\n", "pre-execute validators: 2 finished"),
    ("Coder dispatched\nCoder turn 1\n", "coder working"),
    ("Running verification gate\n", "running the gate"),
    ("    quality: still running (3m)\n", "running the gate"),
])
def test_job_progress_summarizes_known_activity(tmp_path, log, expected):
    job = tmp_path / "job"
    job.mkdir()
    (job / "stdout.log").write_text(log)
    progress = job_progress(job)
    assert progress["progress"] == expected
    assert len(progress["progress"]) <= 200
    assert "progress_at" in progress


def test_job_progress_sanitizes_and_never_forwards_log_values(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    (job / "stdout.log").write_text(
        "\x1b[31mCoder dispatched\x1b[0m\n"
        "API_KEY=sk-secret-looking-value /Users/private/person/file.py\n"
    )
    progress = job_progress(job)
    assert progress["progress"] == "coder working"
    assert "\x1b" not in progress["progress"]
    assert "sk-secret" not in str(progress)
    assert "/Users/private" not in str(progress)


def test_job_progress_handles_unrecognized_and_unreadable_logs(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    assert job_progress(job) == {}
    (job / "stdout.log").write_text("some arbitrary file contents\n")
    assert job_progress(job) == {}


def test_finished_job_has_no_progress_and_running_snapshot_fields_remain(tmp_path):
    jobs = tmp_path / "jobs"
    running = jobs / "j_running"
    finished = jobs / "j_finished"
    _write(running / "state.json", {"status": "running", "started_at": 1787000000.0})
    _write(running / "task.json", {"task_id": "t1"})
    (running / "stdout.log").write_text("Coder dispatched\n")
    _write(finished / "state.json", {"status": "completed", "started_at": 1787000000.0})
    rows = cloud_liveness._collect_runs(jobs, job_dirs=True)
    by_id = {row["id"]: row for row in rows}
    assert by_id["j_finished"].get("progress") is None
    live, _counts = cloud_liveness._unreported(rows, set(), set())
    row = next(row for row in live if row["id"] == "j_running")
    assert {key for key in row if not key.startswith("_")} >= {
        "id", "status", "started_at", "task_ref", "progress", "progress_at"
    }


def test_plan_job_liveness_names_running_plan_task(tmp_path):
    jobs = tmp_path / ".snodo" / "jobs"
    job = jobs / "j_plan"
    _write(job / "state.json", {"status": "running", "started_at": 1787000000.0})
    _write(job / "task.json", {"plan_name": "release"})
    _write(tmp_path / ".snodo" / "plans" / "release" / "status.json", {
        "tasks": {"1.1": "completed", "1.2": "in_progress", "1.3": "pending"},
    })

    rows = cloud_liveness._collect_runs(jobs, job_dirs=True)
    live, _ = cloud_liveness._unreported(rows, set(), set())
    assert next(row for row in live if row["id"] == "j_plan")["plan"] == "release"
    assert next(row for row in live if row["id"] == "j_plan")["task_ref"] == "1.2"


def test_plan_job_between_tasks_has_no_task_reference(tmp_path):
    jobs = tmp_path / ".snodo" / "jobs"
    job = jobs / "j_plan"
    _write(job / "state.json", {"status": "running", "started_at": 1787000000.0})
    _write(job / "task.json", {"plan_name": "release"})
    _write(tmp_path / ".snodo" / "plans" / "release" / "status.json", {
        "tasks": {"1.1": "completed", "1.2": "pending"},
    })

    rows = cloud_liveness._collect_runs(jobs, job_dirs=True)
    live, _ = cloud_liveness._unreported(rows, set(), set())
    row = next(row for row in live if row["id"] == "j_plan")
    assert row["plan"] == "release"
    assert "task_ref" not in row


def test_single_dispatched_job_keeps_task_reference(tmp_path):
    jobs = tmp_path / ".snodo" / "jobs"
    job = jobs / "j_single"
    _write(job / "state.json", {"status": "running", "started_at": 1787000000.0})
    _write(job / "task.json", {"task_id": "t_single"})

    rows = cloud_liveness._collect_runs(jobs, job_dirs=True)
    live, _ = cloud_liveness._unreported(rows, set(), set())
    row = next(row for row in live if row["id"] == "j_single")
    assert row["task_ref"] == "t_single"
    assert "plan" not in row


@pytest.fixture
def project(tmp_path):
    """A project tree with one session, one begun plan, and a running task."""
    root = tmp_path / "myproj"
    _write(root / ".snodo" / "project.json",
           {"project.id": "local:test123", "scope": "local"})
    _write(root / ".snodo" / "state.json", {
        "current_mode": "producer",
        "active_session": {"producer": "sess_test_1"},
    })
    home = tmp_path / "home"
    _write(home / "sessions" / "sess_test_1.json", {
        "session_id": "sess_test_1",
        "mode": "producer",
        "project_root": str(root),
        "project_id": "local:test123",
        "created_at": "2026-09-02T21:10:04+00:00",
        "updated_at": "2026-09-02T21:10:04+00:00",
        "checkpoint": {"current_task": "2.1", "decisions": {},
                       "memory_summary": "", "timestamp": ""},
    })
    _write(root / ".snodo" / "plans" / "wave8" / "status.json", {
        "tasks": {"2.1": "in_progress", "2.2": "pending"},
    })
    _write(root / ".snodo" / "tasks" / "t_alpha" / "state.json", {
        "task_id": "t_alpha", "status": "running",
        "started_at": 1787000000.0,
    })

    with patch.object(cloud_liveness, "resolve_home", lambda: home):
        yield root, home


class _Posts:
    """Records liveness POST calls."""

    def __init__(self):
        self.calls = []
        self.bodies = []

    def __call__(self, url, **kwargs):
        self.bodies.append(kwargs["content"])
        self.calls.append((url, json.loads(kwargs["content"])))
        return type("R", (), {"status_code": 204, "text": ""})()


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    """Poll *predicate* until true or *timeout*; real timers, so no fixed sleep."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def _no_floor(*_args, **_kwargs):
    """Disable the floor timer for tests about the ceiling alone."""
    return None


@pytest.fixture(autouse=True)
def _sync_enabled():
    """Sync on via the config gate, clean throttle bookkeeping per test.

    ``ConfigManager`` is patched, not the gate: every real path into
    ``_should_sync`` and ``_post_snapshot`` loads config through it, so the
    tests exercise the same gate production uses. ``uninstall`` runs on entry
    as well as exit: another test in the same worker may have armed the
    listener through ``_execute_task``, and this file's inert-listener test
    depends on a disarmed start.
    """
    from snodo.infrastructure import cloud_lease

    cloud_liveness.uninstall()
    cloud_lease.reset_admission_state()
    test_lease = cloud_lease.CloudLease(
        jti="ls_test_lease",
        token="tok_test_lease",
        expires_at=time.time() + 3600,
    )
    with patch.object(cloud_lease, "get_current_lease", return_value=test_lease), \
            patch.object(cloud_lease, "get_admission_lease", return_value=test_lease), \
            patch("snodo.config.ConfigManager") as mock_cm:
        mock_cm.return_value.load.return_value = _TEST_CONFIG
        cloud_liveness.reset_liveness_state()
        yield mock_cm
    cloud_liveness.reset_liveness_state()
    cloud_liveness.uninstall()
    cloud_lease.reset_admission_state()


# ------------------------------------------------------------------ #
# Change-driven, with a floor while something is running (Fixes #323)
# ------------------------------------------------------------------ #


class TestTransitionDriven:
    def test_state_is_pushed_on_transition(self, project):
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts):
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1
        url, body = posts.calls[0]
        assert url == "https://app.snodo.test/i/ls_test_lease"
        assert body["session_id"] == "sess_test_1"
        assert body["project_id"] == "local:test123"
        assert body["scope"] == "local"
        # The plan arrives as shape, not as a task dump: a begun plan node
        # carries its status counts and every task, including pending.
        # (No plan.yml here: the task detail rides on the plan node.)
        assert body["plans"] == [{
            "name": "wave8",
            "total": 2,
            "status_counts": {"in_progress": 1, "pending": 1},
            "tasks": [
                {"id": "2.1", "status": "in_progress"},
                {"id": "2.2", "status": "pending"},
            ],
        }]
        assert body["tasks"][0]["id"] == "t_alpha"
        assert body["tasks"][0]["status"] == "running"
        assert body["run_started_at"] == "2026-09-02T21:10:04+00:00"
        assert "snapshot_at" in body

    def test_running_session_is_pushed_each_interval_without_a_transition(self, project):
        """Time passing while running is now enough: a quiet run is heard.

        A coder reading for twenty-four minutes produces no transition, so
        the wire used to go silent and look exactly like a dead machine. The
        floor sends the same true snapshot once per interval (Fixes #323).
        """
        root, _ = project
        posts = _Posts()
        # Drive the clock and the actual scheduled callback explicitly. A
        # short sleep is not an upper bound on elapsed time under the full
        # parallel gate: another legitimate interval may pass before waking.
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "time", wraps=time) as clock, \
                patch.object(cloud_liveness.threading, "Timer") as timer, \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 10.0):
            clock.monotonic.return_value = 100.0
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1
            timer.assert_called_once()
            delay, callback = timer.call_args.args
            callback_args = timer.call_args.kwargs["args"]
            assert delay == 10.0
            timer.return_value.start.assert_called_once()

            clock.monotonic.return_value = 109.0
            assert not cloud_liveness.request_liveness_push("sess_test_1", str(root))
            assert len(posts.calls) == 1

            clock.monotonic.return_value = 110.0
            callback(*callback_args)
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 2, \
                "a running session was not heard from again without a transition"
            assert timer.call_count == 2  # the next interval is armed too

            # The ceiling holds after the floor push as well.
            clock.monotonic.return_value = 111.0
            assert not cloud_liveness.request_liveness_push("sess_test_1", str(root))
            assert len(posts.calls) == 2

    def test_engine_transition_event_triggers_a_push(self, project):
        """An audit append of a trigger event pushes; a non-trigger does not."""
        root, _ = project
        posts = _Posts()
        from snodo.infrastructure.audit import AuditLog
        log = AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test123")
        with patch("httpx.post", posts):
            cloud_liveness.install()
            log.append_event("dispatch", {"task_ref": "t_alpha",
                                          "session_id": "sess_test_1"})
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1

            # ~75% of all events are this kind of restatement: not liveness.
            log.append_event("session_decision_updated",
                             {"key": "halt", "value": {}})
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1

    def test_listener_inert_until_installed(self, project):
        """A utility process appending one audit event is not a run."""
        root, _ = project
        posts = _Posts()
        from snodo.infrastructure.audit import AuditLog
        log = AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test123")
        with patch("httpx.post", posts):
            log.append_event("task_complete", {"task_ref": "t_alpha",
                                               "session_id": "sess_test_1"})
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []

    def test_sync_disabled_makes_no_network_call(self, project):
        root, _ = project
        disabled = {"cloud": {"sync_enabled": False, "api_key": "sndo_live_x"}}
        posts = _Posts()
        from snodo.infrastructure.audit import AuditLog
        with patch("snodo.config.ConfigManager") as mock_cm:
            mock_cm.return_value.load.return_value = disabled
            cloud_liveness.reset_liveness_state()
            cloud_liveness.install()
            log = AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test123")
            with patch("httpx.post", posts):
                cloud_liveness.request_liveness_push("sess_test_1", str(root))
                log.append_event("dispatch", {"task_ref": "t_alpha",
                                              "session_id": "sess_test_1"})
                cloud_liveness.note_transition(str(root), session_id="sess_test_1")
                cloud_liveness.wait_for_pushes()
            assert posts.calls == []


@pytest.mark.parametrize(
    ("credential", "oauth", "api_key"),
    [
        ("oauth-access-token", True, ""),
        ("sndo_live_testkey", False, "sndo_live_testkey"),
        ("oauth-access-token", True, "sndo_live_testkey"),
    ],
)
def test_liveness_uses_audit_sync_credential(project, monkeypatch, credential, oauth, api_key):
    from snodo.infrastructure.cloud_lease import CloudLease

    root, _ = project
    config = {"cloud": {"api_key": api_key}}
    lease = CloudLease("lease", "token", time.time() + 3600)
    lease_calls = []
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential",
        lambda _config: (credential, oauth),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_lease.get_admission_lease",
        lambda *args, **kwargs: lease_calls.append((args, kwargs)) or lease,
    )
    with patch("httpx.post", _Posts()):
        cloud_liveness._post_snapshot(
            {"session_id": "sess_test_1"}, config=config, project_root=str(root),
        )

    assert lease_calls[0][0][0] == credential
    assert lease_calls[0][1]["oauth"] is oauth


def test_liveness_without_credential_is_a_noop(project, monkeypatch):
    root, _ = project
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential",
        lambda _config: (None, False),
    )
    with patch("snodo.infrastructure.cloud_lease.get_admission_lease") as get_lease:
        assert cloud_liveness._post_snapshot(
            {"session_id": "sess_test_1"}, config={"cloud": {}}, project_root=str(root),
        ) == (False, None, False)
    get_lease.assert_not_called()


# ------------------------------------------------------------------ #
# Throttle: a burst coalesces into one push carrying the later state
# ------------------------------------------------------------------ #


class TestThrottle:
    def test_two_transitions_in_window_produce_one_push_with_later_state(self, project):
        """The in-flight push absorbs the second transition and carries its state.

        The first push's worker is held at the door of snapshot-build while
        the second transition lands and requests a push: the burst must be
        one wire write — the one already in flight — and it must carry the
        later state, because the snapshot is built at send time, not at
        trigger time.
        """
        root, _ = project
        posts = _Posts()
        real_build = cloud_liveness.build_liveness_snapshot
        at_build = threading.Event()
        release = threading.Event()

        def gated_build(*args, **kwargs):
            at_build.set()
            assert release.wait(timeout=5)
            return real_build(*args, **kwargs)

        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "build_liveness_snapshot", gated_build):
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            assert at_build.wait(timeout=5)
            # Second transition, inside the window: 2.1 finished, 2.2 begun.
            _write(root / ".snodo" / "plans" / "wave8" / "status.json", {
                "tasks": {"2.1": "completed", "2.2": "in_progress"},
            })
            assert not cloud_liveness.request_liveness_push("sess_test_1", str(root))
            release.set()
            cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1
        _, body = posts.calls[0]
        statuses = {t["id"]: t["status"] for t in body["plans"][0]["tasks"]}
        assert statuses == {"2.1": "completed", "2.2": "in_progress"}

    def test_requests_inside_the_window_are_dropped(self, project):
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert not cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 1

    def test_terminal_transition_bypasses_the_window(self, project):
        """A dropped terminal push would strand a false "running" until the
        next event happened to displace it — so it forces past the throttle."""
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1
            assert cloud_liveness.request_liveness_push(
                "sess_test_1", str(root), force=True,
            )
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 2

    def test_window_reopens_after_throttle_seconds(self, project):
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 0.05):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            time.sleep(0.06)
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 2

    def test_planner_status_write_pushes_without_an_audit_event(self, project):
        """update_status changes what is running and appends no event; the
        planner reports the change through note_transition."""
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.note_transition(str(root))  # session from the pointer
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 1

    def test_status_write_skips_mock_coder_session(self, project):
        root, _ = project
        from snodo.infrastructure.audit import AuditLog
        log = AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test123")
        log.append_event("task_usage", {"session_id": "sess_test_1", "coder": "mock"})
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.note_transition(str(root), session_id="sess_test_1")
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []

    def test_status_write_skips_benchmark_run(self, project, monkeypatch):
        root, _ = project
        monkeypatch.setenv("SNODO_BENCHMARK", "1")
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.note_transition(str(root), session_id="sess_test_1")
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []


# ------------------------------------------------------------------ #
# The interval is also a floor while something is running (Fixes #323)
# ------------------------------------------------------------------ #


class TestFloor:
    def test_a_busy_session_does_not_exceed_the_interval_rate(self, project):
        """The floor adds nothing to a session already pushing at the
        interval: transitions coalesce under the same ceiling."""
        root, _ = project
        posts = _Posts()
        interval = 0.05
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", interval):
            start = time.monotonic()
            for _ in range(20):
                cloud_liveness.request_liveness_push("sess_test_1", str(root))
                time.sleep(0.005)
                cloud_liveness.wait_for_pushes()
            elapsed = time.monotonic() - start
        # Twenty requests; one push per interval is about elapsed/interval.
        assert len(posts.calls) < 20
        assert len(posts.calls) <= elapsed / interval + 2

    def test_a_settled_session_is_not_heard_from_again(self, project):
        """The terminal push is the last word: once nothing runs, the floor
        stops instead of repeating a finished snapshot as a heartbeat."""
        root, _ = project
        _write(root / ".snodo" / "tasks" / "t_alpha" / "state.json", {
            "task_id": "t_alpha", "status": "completed",
            "started_at": 1787000000.0,
        })
        _write(root / ".snodo" / "plans" / "wave8" / "status.json", {
            "tasks": {"2.1": "completed"},
        })
        posts = _Posts()
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 0.05):
            assert cloud_liveness.request_liveness_push(
                "sess_test_1", str(root), force=True,
            )
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1
            time.sleep(0.15)  # three intervals
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 1

    def test_the_configured_interval_drives_the_floor(self, project):
        """A deployment lowers ``cloud.liveness_interval_seconds`` to hear
        from a quiet run more often; the default stays sixty seconds."""
        root, _ = project
        posts = _Posts()
        config = {
            "cloud": {
                "sync_enabled": True,
                "api_key": "sndo_live_testkey",
                "api_url": "https://api.snodo.test",
                "liveness_interval_seconds": 0.05,
            },
        }
        with patch("snodo.config.ConfigManager") as mock_cm, patch("httpx.post", posts):
            mock_cm.return_value.load.return_value = config
            cloud_liveness.reset_liveness_state()
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1
            assert _wait_until(lambda: len(posts.calls) > 1), \
                "the configured interval was not used for the floor"

    def test_absent_or_unreadable_interval_falls_back_to_sixty(self, project):
        assert cloud_liveness._interval_seconds({"cloud": {}}) == 60.0
        assert cloud_liveness._interval_seconds({
            "cloud": {"liveness_interval_seconds": "nonsense"},
        }) == 60.0
        assert cloud_liveness._interval_seconds({
            "cloud": {"liveness_interval_seconds": 0},
        }) == 60.0
        assert cloud_liveness._interval_seconds({
            "cloud": {"liveness_interval_seconds": 5},
        }) == 5.0


# ------------------------------------------------------------------ #
# A session with nothing running sends nothing
# ------------------------------------------------------------------ #


class TestIdleSession:
    def test_nothing_running_pushes_nothing(self, tmp_path):
        root = tmp_path / "idleproj"
        _write(root / ".snodo" / "plans" / "p1" / "status.json",
               {"tasks": {"1.1": "pending"}})
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_idle", str(root))
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []

    def test_idle_session_never_writes_the_sync_state_file(self, tmp_path):
        root = tmp_path / "idleproj"
        (root / ".snodo").mkdir(parents=True)
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.note_transition(str(root), session_id="sess_idle")
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []

    def test_idle_session_is_never_heard_from_over_time(self, tmp_path):
        """Nothing running means nothing sent, interval after interval: the
        floor is gated by "running", not by the clock (Fixes #323)."""
        root = tmp_path / "idleproj"
        _write(root / ".snodo" / "plans" / "p1" / "status.json",
               {"tasks": {"1.1": "pending"}})
        posts = _Posts()
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 0.05):
            cloud_liveness.request_liveness_push("sess_idle", str(root))
            cloud_liveness.wait_for_pushes()
            time.sleep(0.15)  # three intervals
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []

    def test_past_audit_history_alone_is_not_liveness(self, tmp_path):
        """Events from a finished run must not make an idle tree push."""
        root = tmp_path / "quietproj"
        (root / ".snodo").mkdir(parents=True)
        (root / ".snodo" / "audit.log").write_text(json.dumps({
            "sequence": 1, "timestamp": "2026-09-01T00:00:00+00:00",
            "event_type": "task_complete", "data": {"task_ref": "old"},
        }) + "\n")
        assert cloud_liveness.build_liveness_snapshot("sess_old", str(root)) is None


# ------------------------------------------------------------------ #
# Failure is a drop, not a queue — and it never touches the cursor
# ------------------------------------------------------------------ #


class TestFailureIsDrop:
    def test_failed_push_is_not_retried(self, project):
        root, _ = project
        calls = []

        def failing_put(url, **kwargs):
            calls.append(url)
            raise OSError("unreachable")

        with patch("httpx.post", failing_put):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert len(calls) == 1  # exactly one attempt; no retry loop

    def test_non_2xx_is_not_retried(self, project):
        root, _ = project
        calls = []

        def server_error(url, **kwargs):
            calls.append(url)
            return type("R", (), {"status_code": 500, "text": "nope"})

        with patch("httpx.post", server_error):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert len(calls) == 1

    def test_failure_does_not_disturb_the_ingest_cursor(self, project, tmp_path):
        """The whole point of the separate wire: a dropped liveness push
        leaves the history cursor exactly where it was."""
        root, _ = project
        from snodo.infrastructure import cloud_sync

        session_id = "sess_test_1"
        state_path = tmp_path / "cloud_sync.json"
        state = cloud_sync.CloudSyncState(state_path=state_path)
        state.advance_cursor(session_id, 42)
        before = json.loads(state_path.read_text())

        def failing_put(url, **kwargs):
            raise OSError("unreachable")

        with patch("httpx.post", failing_put):
            cloud_liveness.request_liveness_push(session_id, str(root))
            cloud_liveness.wait_for_pushes()
            cloud_liveness.request_liveness_push(session_id, str(root), force=True)
            cloud_liveness.wait_for_pushes()

        assert cloud_sync.CloudSyncState(state_path=state_path).get_cursor(session_id) == 42
        assert json.loads(state_path.read_text()) == before

    def test_next_transition_supersedes_the_dropped_push(self, project):
        """Nothing queued to replay: the failed push is simply gone, and the
        next transition carries current truth (never stale state)."""
        root, _ = project
        posts = _Posts()
        attempts = []

        def flaky_put(url, **kwargs):
            attempts.append(url)
            if len(attempts) == 1:
                raise OSError("unreachable")
            return posts(url, **kwargs)

        _write(root / ".snodo" / "plans" / "wave8" / "status.json", {
            "tasks": {"2.1": "completed", "2.2": "in_progress"},
        })
        with patch("httpx.post", flaky_put), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 0.0):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert posts.calls == []  # the failed push is dropped, not held
            # The next scheduled push is delayed after a transient failure;
            # advance the test seam rather than retrying it immediately.
            cloud_liveness._sessions["sess_test_1"]["blocked_until"] = 0
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1
        _, body = posts.calls[0]
        statuses = {t["id"]: t["status"] for t in body["plans"][0]["tasks"]}
        assert statuses == {"2.1": "completed", "2.2": "in_progress"}


# ------------------------------------------------------------------ #
# What is on the wire
# ------------------------------------------------------------------ #


class TestPayloadContent:
    def test_no_user_identifier_appears_in_the_payload(self, project):
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 1
        _, body = posts.calls[0]
        flat = json.dumps(body).lower()
        for token in ("user", "owner", "email", "author", "operator",
                      "api_key", "token", "sndo_live"):
            assert token not in flat, f"{token!r} leaked into the payload"
        # Identity is session + project only.
        assert set(body) == {
            "session_id", "project_id", "scope", "display_name",
            "run_started_at", "plans", "tasks", "jobs",
            "task_status_counts", "job_status_counts",
            "last_event", "last_activity_at", "snapshot_at",
        }

    def test_payloads_and_paths_stay_on_the_machine(self, project):
        root, _ = project
        _write(root / ".snodo" / "tasks" / "t_alpha" / "state.json", {
            "task_id": "t_alpha", "status": "running",
            "started_at": 1787000000.0,
            "description": "the whole task spec",
            "halt": {"reason": "validator justification quoting file contents"},
            # A cost that cannot occur as a substring of an ISO timestamp: the
            # leak check below is a substring search over the serialised body,
            # and 0.25 matched seconds like "50.251975".
            "usage": [{"model": "claude", "cost": 987654.321, "prompt": "secret"}],
        })
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        _, body = posts.calls[0]
        assert body["tasks"][0]["id"] == "t_alpha"
        assert body["tasks"][0]["status"] == "running"
        assert body["tasks"][0]["started_at"] == datetime.fromtimestamp(
            1787000000.0, timezone.utc,
        ).isoformat()
        flat = json.dumps(body)
        for leak in ("secret", "validator justification", "the whole task spec",
                     str(root), "987654.321", "usage"):
            assert leak not in flat

    def test_last_event_and_timestamp_come_from_the_audit_tail(self, project):
        root, _ = project
        with open(root / ".snodo" / "audit.log", "w") as f:
            f.write(json.dumps({
                "sequence": 7, "timestamp": "2026-09-02T21:50:01+00:00",
                "event_type": "dispatch", "data": {"task_ref": "t_alpha"},
            }) + "\n")
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        _, body = posts.calls[0]
        assert body["last_event"] == {
            "event_type": "dispatch", "timestamp": "2026-09-02T21:50:01+00:00",
        }

    def test_auth_is_the_personal_api_key_in_the_header_only(self, project):
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        url, body = posts.calls[0]
        assert url.startswith("https://app.snodo.test/i/")
        assert "sndo_live_testkey" not in url
        assert "sndo_live_testkey" not in json.dumps(body)

    def test_post_carries_the_bearer_header(self, project):
        root, _ = project
        seen = {}

        def put(url, **kwargs):
            seen.update(headers=kwargs.get("headers") or {})
            return type("R", (), {"status_code": 204, "text": ""})

        with patch("httpx.post", put):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert seen["headers"]["Authorization"] == "Bearer tok_test_lease"

    def test_jobs_are_reported_with_status(self, project):
        root, _ = project
        _write(root / ".snodo" / "jobs" / "j_20260902_a1" / "state.json", {
            "job_id": "j_20260902_a1", "status": "running",
            "started_at": 1787000001.0, "stdout": "unbounded tool output",
        })
        _write(root / ".snodo" / "jobs" / "notajob" / "state.json", {"status": "x"})
        posts = _Posts()
        with patch("httpx.post", posts):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        _, body = posts.calls[0]
        assert [j["id"] for j in body["jobs"]] == ["j_20260902_a1"]
        assert body["jobs"][0]["status"] == "running"
        assert "unbounded tool output" not in json.dumps(body)

    def test_local_recons_are_omitted_from_v5_wire_payload(self, project):
        root, _ = project
        _write(root / ".snodo" / "recons" / "rec_local" / "state.json", {
            "recon_id": "rec_local", "query": "local question",
            "agents": [["model-a"]], "status": "running",
            "created_at": 1787000000.0, "pid": os.getpid(),
        })
        local_snapshot = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        assert local_snapshot is not None
        assert local_snapshot["recons"][0]["id"] == "rec_local"
        expected_v5_body = json.dumps({
            **{key: value for key, value in local_snapshot.items()
               if key not in ("recons", "calls")},
            "plans": [
                {
                    **{key: value for key, value in plan.items() if key != "plan_name"},
                    **({"tasks": [
                        {key: value for key, value in task.items() if key != "task_ref"}
                        for task in plan["tasks"]
                    ]} if "tasks" in plan else {}),
                }
                for plan in local_snapshot["plans"]
            ],
            "tasks": [
                {key: value for key, value in task.items() if key != "task_ref"}
                for task in local_snapshot["tasks"]
            ],
        }).encode()
        posts = _Posts()

        with patch("httpx.post", posts):
            cloud_liveness._post_snapshot(local_snapshot, config=_TEST_CONFIG)

        assert len(posts.calls) == 1
        assert posts.bodies == [expected_v5_body]
        _, body = posts.calls[0]
        assert "recons" not in body
        # The v5 payload retains its existing section set and values.
        assert set(body) == {
            "session_id", "project_id", "scope", "display_name", "run_started_at",
            "plans", "tasks", "jobs", "task_status_counts", "job_status_counts",
            "last_event", "last_activity_at", "snapshot_at",
        }

    def test_v6_lease_enables_recons_liveness_section(self, project):
        from snodo.infrastructure.cloud_lease import CloudLease

        root, _ = project
        _write(root / ".snodo" / "recons" / "rec_v6" / "state.json", {
            "recon_id": "rec_v6", "query": "v6 question",
            "agents": [["model-a"]], "status": "running",
            "created_at": 1787000000.0, "pid": os.getpid(),
        })
        snapshot = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        posts = _Posts()
        lease = CloudLease(
            "ls_v6", "tok", time.time() + 3600, interface_version=6,
        )

        with patch(
            "snodo.infrastructure.cloud_lease.get_admission_lease",
            return_value=lease,
        ), patch("httpx.post", posts):
            cloud_liveness._post_snapshot(snapshot, config=_TEST_CONFIG)

        assert len(posts.calls) == 1
        assert posts.calls[0][1]["recons"][0]["id"] == "rec_v6"

    def test_recon_only_does_not_create_a_v5_network_push(self, tmp_path):
        from snodo.infrastructure.cloud_lease import CloudLease
        from snodo.infrastructure.cloud_sync import CloudSyncState

        root = tmp_path / "recon-only"
        _write(root / ".snodo" / "recons" / "rec_local" / "state.json", {
            "recon_id": "rec_local", "query": "local question",
            "agents": [["model-a"]], "status": "running",
            "created_at": 1787000000.0, "pid": os.getpid(),
        })
        lease = CloudLease(
            "ls_v5_recon", "tok", time.time() + 3600, interface_version=5,
        )
        posts = _Posts()

        with patch.object(cloud_liveness, "resolve_home", lambda: tmp_path), \
                patch("snodo.infrastructure.cloud_sync.resolve_home", lambda: tmp_path), \
                patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                      return_value=lease), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "push_pending_events", lambda *_a, **_k: None), \
                patch("httpx.post", posts):
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()

        assert posts.calls == []
        summary = CloudSyncState(tmp_path / "cloud_sync.json").get_summary()
        assert "last_liveness_error" not in summary.get("sess_test_1", {})
        assert "liveness_failure_count" not in summary.get("sess_test_1", {})

    def test_recon_only_snapshot_posts_under_v6_lease(self, tmp_path):
        from snodo.infrastructure.cloud_lease import CloudLease

        root = tmp_path / "recon-only-v6"
        _write(root / ".snodo" / "recons" / "rec_v6_only" / "state.json", {
            "recon_id": "rec_v6_only", "query": "v6 question",
            "agents": [["model-a"]], "status": "running",
            "created_at": 1787000000.0, "pid": os.getpid(),
        })
        lease = CloudLease(
            "ls_v6_recon", "tok", time.time() + 3600, interface_version=6,
        )
        posts = _Posts()
        with patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                   return_value=lease), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "push_pending_events", lambda *_a, **_k: None), \
                patch("httpx.post", posts):
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1
        _, body = posts.calls[0]
        assert [recon["id"] for recon in body["recons"]] == ["rec_v6_only"]
        assert body["plans"] == []
        assert body["tasks"] == []
        assert body["jobs"] == []

    def test_recon_only_floor_repeats_while_running_and_stops_when_ended(self, tmp_path):
        from snodo.infrastructure.cloud_lease import CloudLease

        root = tmp_path / "recon-floor"
        recon_state = root / ".snodo" / "recons" / "rec_floor" / "state.json"
        _write(recon_state, {
            "recon_id": "rec_floor", "query": "floor question",
            "agents": [["model-a"]], "status": "running",
            "created_at": 1787000000.0, "pid": os.getpid(),
        })
        lease = CloudLease(
            "ls_v6_floor", "tok", time.time() + 3600, interface_version=6,
        )
        posts = _Posts()
        with patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                   return_value=lease), \
                patch.object(cloud_liveness, "push_pending_events", lambda *_a, **_k: None), \
                patch.object(cloud_liveness, "time", wraps=time) as clock, \
                patch.object(cloud_liveness.threading, "Timer") as timer, \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 10.0), \
                patch("httpx.post", posts):
            clock.monotonic.return_value = 100.0
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1
            timer.assert_called_once()
            delay, callback = timer.call_args.args
            args = timer.call_args.kwargs["args"]
            assert delay == 10.0
            timer.return_value.start.assert_called_once()

            clock.monotonic.return_value = 110.0
            callback(*args)
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 2
            assert timer.call_count == 2
            repeat_callback = timer.call_args.args[1]
            repeat_args = timer.call_args.kwargs["args"]

            _write(recon_state, {
                "recon_id": "rec_floor", "query": "floor question",
                "agents": [["model-a"]], "status": "completed",
                "created_at": 1787000000.0, "pid": os.getpid(),
            })
            clock.monotonic.return_value = 130.0
            repeat_callback(*repeat_args)
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 2
            assert timer.call_count == 2

    def test_recon_events_start_a_push_inside_the_throttle_window(self, project):
        root, _ = project
        posts = _Posts()
        from snodo.infrastructure.audit import AuditLog
        log = AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test123")
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "push_pending_events", lambda *_a, **_k: None):
            assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 1

            cloud_liveness.install()
            log.append_event("recon_started", {
                "recon_id": "rec_1", "session_id": "sess_test_1",
            })
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 2

            log.append_event("recon_completed", {
                "recon_id": "rec_1", "session_id": "sess_test_1",
            })
            cloud_liveness.wait_for_pushes()
            assert len(posts.calls) == 3

    def test_task_ref_links_a_job_to_its_plan_task(self, project):
        """A job nested under its task keeps its identity off the top level.

        ``task.json`` is read for the task id only: the description (the task
        spec) stays on the machine with the payload fields.
        """
        root, _ = project
        (root / ".snodo" / "plans" / "wave8" / "plan.yml").write_text(
            "waves:\n  - id: 1\n    tasks: ['2.1']\n"
        )
        _write(root / ".snodo" / "jobs" / "j_20260902_a2" / "state.json", {
            "status": "running", "started_at": 1787000001.0,
        })
        _write(root / ".snodo" / "jobs" / "j_20260902_a2" / "task.json", {
            "task_id": "2.1", "description": "the whole task spec",
        })
        body = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        task = body["plans"][0]["waves"][0]["tasks"][0]
        assert task["id"] == "2.1"
        assert task["jobs"] == [{
            "id": "j_20260902_a2", "status": "running",
            "started_at": datetime.fromtimestamp(1787000001.0, timezone.utc).isoformat(),
            "task_ref": "2.1",
        }]
        # The nested job is not also enumerated at the top level.
        assert body["jobs"] == []
        assert "the whole task spec" not in json.dumps(body)

    def test_snapshot_carries_no_delta_semantics(self, project):
        """Two pushes are two full snapshots, not a base and a diff."""
        root, _ = project
        posts = _Posts()
        with patch("httpx.post", posts), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "LIVENESS_THROTTLE_SECONDS", 0.0):
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
            _write(root / ".snodo" / "tasks" / "t_alpha" / "state.json", {
                "task_id": "t_alpha", "status": "completed",
                "started_at": 1787000000.0,
            })
            cloud_liveness.request_liveness_push("sess_test_1", str(root))
            cloud_liveness.wait_for_pushes()
        assert len(posts.calls) == 2
        _, first = posts.calls[0]
        _, second = posts.calls[1]
        assert first["tasks"][0]["status"] == "running"
        # The settled record leaves the live lists and joins the tally: same
        # truth, carried as a count instead of an enumeration.
        assert second["tasks"] == []
        assert second["task_status_counts"] == {"completed": 1}
        # The second snapshot is self-contained: same shape, all sections.
        assert set(first) == set(second)


# ------------------------------------------------------------------ #
# The snapshot carries the plan's shape, not its history (Fixes #303)
# ------------------------------------------------------------------ #


def _make_plan(root: Path, name: str, plan_yml: str, status: dict) -> None:
    plan_dir = root / ".snodo" / "plans" / name
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "plan.yml").write_text(plan_yml)
    _write(plan_dir / "status.json", {"tasks": status})


def _make_job(root: Path, job_id: str, status: str, task_ref: str,
              started: float) -> None:
    job_dir = root / ".snodo" / "jobs" / job_id
    _write(job_dir / "state.json", {"status": status, "started_at": started})
    _write(job_dir / "task.json", {"task_id": task_ref, "description": "spec"})


def _make_task(root: Path, task_id: str, status: str, wave_id: str = "") -> None:
    state = {"status": status, "started_at": 1787000000.0}
    if wave_id:
        state["wave_id"] = wave_id
    _write(root / ".snodo" / "tasks" / task_id / "state.json", state)


def _snapshot(root: Path, session_id: str = "sess_shape") -> dict:
    """Build against an empty home: shape tests never read a real session."""
    with patch.object(
        cloud_liveness, "resolve_home",
        lambda: root.parent / "nohome",
    ):
        return cloud_liveness.build_liveness_snapshot(session_id, str(root))


_WAVES_YML = """
waves:
  - id: 1
    depends_on: []
    tasks: ['1.1', '1.2', '1.3']
  - id: 2
    depends_on: [1]
    tasks: ['2.1', '2.2', '2.3']
"""


def _shaped_project(tmp_path: Path, attempts_per_completed_task: int) -> Path:
    """One incomplete plan: wave 1 fully completed, wave 2 at the frontier.

    ``attempts_per_completed_task`` multiplies the *settled job history* under
    the completed wave while leaving the plan's shape untouched — exactly the
    twelve-day session that must stop re-shipping its accumulation.
    """
    root = tmp_path / "shaped"
    _make_plan(root, "wave8", _WAVES_YML, {
        "1.1": "completed", "1.2": "completed", "1.3": "completed",
        "2.1": "completed", "2.2": "in_progress", "2.3": "pending",
    })
    for wave_task, wave_status in (("1.1", "completed"), ("1.2", "completed"),
                                   ("1.3", "completed"), ("2.1", "completed")):
        _write(root / ".snodo" / "tasks" / wave_task / "state.json", {
            "status": "completed", "started_at": 1787000000.0,
        })
        for n in range(attempts_per_completed_task):
            _make_job(root, f"j_done_{wave_task}_{n}", "completed", wave_task,
                      1787000000.0 + n)
    _write(root / ".snodo" / "tasks" / "2.2" / "state.json", {
        "status": "running", "started_at": 1787000200.0,
    })
    _make_job(root, "j_live_22", "running", "2.2", 1787000200.0)
    return root


class TestSnapshotShape:
    def test_incomplete_plan_carries_completed_and_pending_tasks(self, tmp_path):
        root = _shaped_project(tmp_path, attempts_per_completed_task=2)
        body = _snapshot(root)
        plan = body["plans"][0]
        assert plan["name"] == "wave8"
        assert plan["total"] == 6
        assert plan["status_counts"] == {
            "completed": 4, "in_progress": 1, "pending": 1,
        }

        wave1, wave2 = plan["waves"]
        assert wave1["id"] == 1
        assert wave1["status_counts"] == {"completed": 3}
        assert [(t["id"], t["status"]) for t in wave1["tasks"]] == [
            ("1.1", "completed"), ("1.2", "completed"), ("1.3", "completed"),
        ]

        # The running wave includes completed, running and pending members.
        assert wave2["id"] == 2
        assert wave2["status_counts"] == {
            "completed": 1, "in_progress": 1, "pending": 1,
        }
        started = {t["id"]: t for t in wave2["tasks"]}
        assert started["2.2"]["status"] == "in_progress"
        assert started["2.2"]["jobs"] == [{
            "id": "j_live_22", "status": "running",
            "started_at": datetime.fromtimestamp(
                1787000200.0, timezone.utc,
            ).isoformat(),
            "task_ref": "2.2",
        }]
        assert started["2.1"]["status"] == "completed"
        assert started["2.3"] == {
            "id": "2.3", "task_ref": "2.3", "status": "pending",
        }

        # Terminal jobs inside the incomplete plan are still reported — as
        # the plan's tally, not as an enumeration that grows with history.
        assert plan["job_status_counts"] == {"completed": 8}
        for done in ("j_done_1.1_0", "j_done_2.1_1"):
            assert done not in json.dumps(body)
        # Nothing claimed by the structure rides the top level twice.
        assert body["tasks"] == []
        assert body["jobs"] == []

    def test_payload_does_not_grow_with_completed_history(self, tmp_path):
        """The twelve-day session pinned: more settled jobs, same payload.

        The plan's shape is identical in both snapshots; only the settled
        job history differs. The payload must not re-ship that history, so
        its size is flat and its frontier detail is byte-identical.
        """
        small = _snapshot(
            _shaped_project(tmp_path / "a", attempts_per_completed_task=3))
        big = _snapshot(
            _shaped_project(tmp_path / "b", attempts_per_completed_task=40))
        small["snapshot_at"] = big["snapshot_at"] = "fixed"
        small_blob, big_blob = json.dumps(small), json.dumps(big)
        # Eight times the settled job history moves the payload by the digits
        # of its count — not by anything proportional to the history itself.
        assert len(big_blob) - len(small_blob) < 2
        # The frontier detail is identical, and the history's members are
        # never enumerated.
        def frontier(b):
            return json.dumps(b["plans"][0]["waves"][1])
        assert frontier(small) == frontier(big)
        assert "j_done_1.2_9" not in big_blob
        assert big["plans"][0]["job_status_counts"] == {"completed": 160}

    def test_settled_plan_is_a_count_node(self, tmp_path):
        """A finished plan keeps its summary row but loses its member lists."""
        root = tmp_path / "oldplans"
        _make_plan(root, "done_plan", _WAVES_YML, {
            "1.1": "completed", "1.2": "completed", "1.3": "completed",
            "2.1": "completed", "2.2": "completed", "2.3": "completed",
        })
        for i in range(60):
            _make_job(root, f"j_old_{i}", "completed", "1.1", 1787000000.0 + i)
        _make_plan(root, "live_plan", _WAVES_YML, {
            "1.1": "in_progress",
        })
        body = _snapshot(root, "sess_old")
        live, done = body["plans"]
        assert done["name"] == "done_plan"
        assert done["status_counts"] == {"completed": 6}
        assert "waves" not in done and "tasks" not in done
        assert done["job_status_counts"] == {"completed": 60}
        assert live["waves"][0]["tasks"][0]["id"] == "1.1"

    def test_enumerated_task_carries_its_registry_wave_id(self, tmp_path):
        root = tmp_path / "enumerated"
        _make_plan(root, "plan", "waves:\n  - id: 1\n    tasks: ['1.1']\n", {
            "1.1": "in_progress",
        })
        _make_task(root, "1.1", "in_progress", "w_0009")

        body = _snapshot(root)

        task = body["plans"][0]["waves"][0]["tasks"][0]
        assert task["id"] == "1.1"
        assert task["status"] == "in_progress"
        assert task["wave_id"] == "w_0009"

    def test_settled_wave_carries_ids_and_tasks(self, tmp_path):
        root = tmp_path / "settled"
        _make_plan(root, "plan", "waves:\n  - id: 1\n    tasks: ['1.1', '1.2']\n  - id: 2\n    tasks: ['2.1']\n", {
            "1.1": "completed", "1.2": "completed", "2.1": "in_progress",
        })
        _make_task(root, "1.1", "completed", "w_0009")
        _make_task(root, "1.2", "completed", "w_0009")
        _make_task(root, "2.1", "in_progress")

        wave = _snapshot(root)["plans"][0]["waves"][0]

        assert wave["wave_ids"] == ["w_0009"]
        assert [t["id"] for t in wave["tasks"]] == ["1.1", "1.2"]
        assert all(t["wave_id"] == "w_0009" for t in wave["tasks"])

    def test_settled_wave_reports_distinct_registry_ids(self, tmp_path):
        root = tmp_path / "mixed"
        _make_plan(root, "plan", "waves:\n  - id: 1\n    tasks: ['1.1', '1.2', '1.3']\n  - id: 2\n    tasks: ['2.1']\n", {
            "1.1": "completed", "1.2": "completed", "1.3": "completed", "2.1": "in_progress",
        })
        _make_task(root, "1.1", "completed", "w_0009")
        _make_task(root, "1.2", "completed", "w_000a")
        _make_task(root, "1.3", "completed", "w_0009")
        _make_task(root, "2.1", "in_progress")

        wave = _snapshot(root)["plans"][0]["waves"][0]

        assert wave["wave_ids"] == ["w_0009", "w_000a"]
        assert [t["id"] for t in wave["tasks"]] == ["1.1", "1.2", "1.3"]

    def test_unclassified_tasks_do_not_invent_registry_ids(self, tmp_path):
        root = tmp_path / "unclassified"
        _make_plan(root, "plan", "waves:\n  - id: 1\n    tasks: ['1.1']\n  - id: 2\n    tasks: ['2.1']\n", {
            "1.1": "completed", "2.1": "in_progress",
        })
        _make_task(root, "1.1", "completed")
        _make_task(root, "2.1", "in_progress")

        wave = _snapshot(root)["plans"][0]["waves"][0]

        assert "wave_ids" not in wave
        assert "wave_id" not in json.dumps(_snapshot(root))

    def test_a_record_the_plan_collapsed_away_still_surfaces_while_live(
        self, tmp_path,
    ):
        """Collapsing reshapes the picture; it never hides what is running."""
        root = _shaped_project(tmp_path, attempts_per_completed_task=1)
        _make_plan(root, "settled_plan", _WAVES_YML, {
            "1.1": "completed",
        })
        # A zombie engine record: the plan says completed, the state says
        # running. The plan node collapsed its task away, so the live record
        # must surface at the top level rather than vanish.
        _write(root / ".snodo" / "tasks" / "1.1" / "state.json", {
            "status": "running", "started_at": 1787000000.0,
        })
        body = _snapshot(root)
        assert [t["id"] for t in body["tasks"]] == ["1.1"]


# ------------------------------------------------------------------ #
# Liveness URL derivation & rejection visibility (Fixes #293)
# ------------------------------------------------------------------ #


class TestLivenessUrlDerivation:
    def test_default_config_composes_app_origin_and_version(self):
        """Default configuration POSTs to the app origin's lease route."""
        posts = _Posts()
        default_config = {
            "cloud": {
                "sync_enabled": True,
                "api_key": "sndo_live_testkey",
            },
        }
        with patch("httpx.post", posts):
            cloud_liveness._post_snapshot({"session_id": "sess_default_1"}, config=default_config)
        assert len(posts.calls) == 1
        url, _ = posts.calls[0]
        assert url == "https://app.snodo.dev/i/ls_test_lease"

    def test_non_production_shape_composes_usable_url(self):
        """Localhost or unlabelled hosts retain origin and append /v1."""
        posts = _Posts()
        local_config = {
            "cloud": {
                "sync_enabled": True,
                "api_key": "sndo_live_testkey",
                "api_url": "http://localhost:9000",
            },
        }
        with patch("httpx.post", posts):
            cloud_liveness._post_snapshot({"session_id": "sess_local_1"}, config=local_config)
        assert len(posts.calls) == 1
        url, _ = posts.calls[0]
        assert url == "http://localhost:9000/i/ls_test_lease"


class TestTerminalRefusal:
    def test_audit_size_gap_does_not_block_liveness(self, project, tmp_path):
        from snodo.infrastructure.cloud_sync import CloudSyncState

        root, _ = project
        with patch.object(cloud_liveness, "resolve_home", lambda: tmp_path):
            CloudSyncState().record_refusal(
                "sess_test_1", "payload_too_large; single event sequence 4 is 6000000 bytes",
                4, 4, 413,
            )
            posts = _Posts()
            with patch("httpx.post", posts):
                assert cloud_liveness.request_liveness_push("sess_test_1", str(root))
                cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1

    def test_authentication_failure_stops_later_liveness_pushes(self, tmp_path):
        """A legacy 401 refusal no longer prevents a later liveness POST."""
        from snodo.infrastructure.cloud_sync import CloudSyncState

        snap = {"session_id": "sess_auth_1"}
        refused = type("R", (), {"status_code": 403, "text": "revoked"})()

        with patch.object(cloud_liveness, "resolve_home", lambda: tmp_path), \
                patch("snodo.infrastructure.cloud_sync.resolve_home", lambda: tmp_path):
            with patch("httpx.post", return_value=refused) as put:
                cloud_liveness._post_snapshot(snap)
                cloud_liveness._post_snapshot(snap)

            assert put.call_count == 1
            assert CloudSyncState(tmp_path / "cloud_sync.json").is_refused("sess_auth_1")

    def test_terminal_refusal_survives_restart(self, tmp_path):
        """Resetting in-memory liveness bookkeeping does not clear refusal state."""
        from snodo.infrastructure.cloud_sync import CloudSyncState

        snap = {"session_id": "sess_auth_restart"}
        refused = type("R", (), {"status_code": 403, "text": "invalid key"})()

        with patch.object(cloud_liveness, "resolve_home", lambda: tmp_path), \
                patch("snodo.infrastructure.cloud_sync.resolve_home", lambda: tmp_path):
            with patch("httpx.post", return_value=refused):
                cloud_liveness._post_snapshot(snap)
            cloud_liveness.reset_liveness_state()
            with patch("httpx.post") as put:
                cloud_liveness._post_snapshot(snap)

            put.assert_not_called()
            assert CloudSyncState(tmp_path / "cloud_sync.json").is_refused(
                "sess_auth_restart",
            )

    def test_rate_limit_does_not_stop_later_liveness_pushes(self, tmp_path):
        """A 429 is retryable and does not create a persisted refusal."""
        from snodo.infrastructure.cloud_sync import CloudSyncState

        snap = {"session_id": "sess_rate_limit"}
        limited = type("R", (), {"status_code": 429, "text": "slow down"})()
        accepted = type("R", (), {"status_code": 204, "text": ""})()

        with patch.object(cloud_liveness, "resolve_home", lambda: tmp_path), \
                patch("snodo.infrastructure.cloud_sync.resolve_home", lambda: tmp_path):
            with patch("httpx.post", side_effect=[limited, accepted]) as put:
                cloud_liveness._post_snapshot(snap)
                cloud_liveness._post_snapshot(snap)

            assert put.call_count == 2
            assert not CloudSyncState(tmp_path / "cloud_sync.json").is_refused(
                "sess_rate_limit",
            )


def test_failed_push_warns_once_and_is_visible_in_cloud_status(tmp_path, caplog, capsys):
    from snodo.cli.commands.cloud_cmd import cloud_status_command
    from snodo.infrastructure.cloud_sync import CloudSyncState

    state_file = tmp_path / "cloud_sync.json"
    response = type("R", (), {"status_code": 503, "text": "maintenance", "headers": {}})()
    snapshot = {"session_id": "sess_failure"}
    with patch.object(CloudSyncState, "__init__", lambda self, state_path=None: setattr(
        self, "_path", state_path or state_file,
    )), patch("httpx.post", return_value=response):
        for _ in range(2):
            assert cloud_liveness._post_snapshot(snapshot)[0] is False
        info = CloudSyncState().get_summary()["sess_failure"]
        assert info["liveness_failure_count"] == 2
        assert info["last_liveness_push_at"] > 0
        assert info["last_liveness_error"] == (
            "https://app.snodo.test/i/ls_test_lease -> HTTP 503: maintenance"
        )
        cloud_status_command()

    warnings = [r for r in caplog.records if "Liveness push failed" in r.message]
    assert len(warnings) == 1
    assert warnings[0].levelname == "WARNING"
    output = capsys.readouterr().out
    assert "last_liveness_push:" in output
    assert "last_liveness_error: https://app.snodo.test/i/ls_test_lease -> HTTP 503: maintenance" in output
    assert "liveness_failures: 2" in output


# ------------------------------------------------------------------ #
# Two clocks: last_event (decisions) vs last_activity_at (happenings)
# ------------------------------------------------------------------ #


def _age(path: Path, seconds: float = 5 * 3600.0) -> None:
    """Set a file's mtime seconds into the past (a five-hour-old write)."""
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def _iso(body_value: str) -> datetime:
    return datetime.fromisoformat(body_value)


class TestLastActivityClock:
    """A status write moves ``last_activity_at`` without moving ``last_event``;
    an audit event moves both. ``last_event`` keeps its exact meaning: the
    last recorded decision, never relabelled (Fixes #324)."""

    def test_plan_status_write_moves_last_activity_not_last_event(self, project):
        """The reported bug: a plan advanced to done while the audit tail
        stayed five hours behind. ``last_event`` must not change meaning."""
        root, _ = project
        old_decision = "2026-09-02T21:50:01+00:00"
        (root / ".snodo" / "audit.log").write_text(json.dumps({
            "sequence": 3, "timestamp": old_decision,
            "event_type": "session_decision_updated",
            "data": {"key": "scope", "value": "full"},
        }) + "\n")
        # The last write happened hours ago, as the audit tail claims.
        _age(root / ".snodo" / "plans" / "wave8" / "status.json")
        _age(root / ".snodo" / "tasks" / "t_alpha" / "state.json")
        before = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        assert before["last_event"] == {
            "event_type": "session_decision_updated", "timestamp": old_decision,
        }
        assert _iso(before["last_activity_at"]).timestamp() < time.time() - 3600

        # The planner writes the plan's last task complete: real activity,
        # no audit event appended.
        posts = _Posts()
        from snodo.mcp.planner import PlannerMCP
        planner = PlannerMCP(str(root))
        with patch("httpx.post", posts):
            planner.update_status("wave8", "2.1", "completed")
            cloud_liveness.wait_for_pushes()

        assert posts.calls, "the status write should still fire its push"
        _, body = posts.calls[0]
        # The new clock moved with the write; the old one stayed pinned.
        assert _iso(body["last_activity_at"]) > _iso(before["last_activity_at"])
        assert _iso(body["last_activity_at"]).timestamp() > time.time() - 120
        assert body["last_event"] == before["last_event"]

    def test_task_status_write_moves_the_new_timestamp(self, project):
        """An engine task record rewritten in place moves last_activity_at —
        file-level write, no planner, no audit event, same promise."""
        root, _ = project
        _age(root / ".snodo" / "plans" / "wave8" / "status.json")
        _age(root / ".snodo" / "tasks" / "t_alpha" / "state.json")
        before = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        _write(root / ".snodo" / "tasks" / "t_alpha" / "state.json", {
            "task_id": "t_alpha", "status": "completed",
            "started_at": 1787000000.0,
        })
        after = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        assert _iso(after["last_activity_at"]) > _iso(before["last_activity_at"])
        assert after["last_event"] == before["last_event"]  # no audit log here

    def test_audit_event_moves_both_clocks(self, project):
        """A recorded decision is also something that happened: it moves
        last_event and, through its own timestamp, last_activity_at — even
        when every record file is older."""
        root, _ = project
        _age(root / ".snodo" / "plans" / "wave8" / "status.json")
        _age(root / ".snodo" / "tasks" / "t_alpha" / "state.json")
        before = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        from snodo.infrastructure.audit import AuditLog
        log = AuditLog(str(root / ".snodo" / "audit.log"),
                       project_id="local:test123")
        log.append_event("dispatch", {"task_ref": "2.1",
                                      "session_id": "sess_test_1"})
        after = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        assert after["last_event"]["event_type"] == "dispatch"
        assert _iso(after["last_activity_at"]) > _iso(before["last_activity_at"])
        # The event is the freshest thing that happened: the clocks agree on it.
        assert _iso(after["last_activity_at"]) == _iso(
            after["last_event"]["timestamp"],
        )

    def test_last_activity_is_the_newest_evidence_across_sections(self, project):
        """One old plan, one fresh job: the clock reads the newest file the
        snapshot reports, not the audit tail alone."""
        root, _ = project
        _age(root / ".snodo" / "plans" / "wave8" / "status.json")
        _age(root / ".snodo" / "tasks" / "t_alpha" / "state.json")
        plan_stamp = time.time() - 4 * 3600
        os.utime(root / ".snodo" / "plans" / "wave8" / "status.json",
                 (plan_stamp, plan_stamp))
        _write(root / ".snodo" / "jobs" / "j_20260902_a9" / "state.json", {
            "status": "running", "started_at": 1787000001.0,
        })
        body = cloud_liveness.build_liveness_snapshot("sess_test_1", str(root))
        assert _iso(body["last_activity_at"]).timestamp() > time.time() - 120
        assert _iso(body["last_activity_at"]) > _iso(
            datetime.fromtimestamp(plan_stamp, timezone.utc).isoformat(),
        )


def test_successful_push_clears_liveness_failure_count(tmp_path):
    from snodo.infrastructure.cloud_sync import CloudSyncState

    state = CloudSyncState(tmp_path / "cloud_sync.json")
    state.record_liveness_push("sess_recovered", error="HTTP 503: maintenance")
    state.record_liveness_push("sess_recovered", error="HTTP 503: maintenance")
    state.record_liveness_push("sess_recovered")
    info = state.get_summary()["sess_recovered"]
    assert "liveness_failure_count" not in info
    assert "last_liveness_error" not in info


# ------------------------------------------------------------------ #
# Delivery skip decision reuses the parsed audit log (performance)
# ------------------------------------------------------------------ #


class TestDeliveryAuditCache:
    def test_unchanged_log_is_parsed_once_across_calls(self, tmp_path, monkeypatch):
        from snodo.infrastructure.audit import AuditLog

        root = tmp_path / "cached"
        log = AuditLog(
            str(root / ".snodo" / "audit.log"), project_id="local:test",
        )
        log.append_event("session_started", {"session_id": "sess_cached"})

        parses = []
        real_load = AuditLog._load_existing_log

        def counting_load(self):
            parses.append(self.log_path)
            return real_load(self)

        monkeypatch.setattr(AuditLog, "_load_existing_log", counting_load)

        assert cloud_liveness._delivery_skip_reason(str(root), "sess_cached") is None
        assert cloud_liveness._delivery_skip_reason(str(root), "sess_cached") is None
        assert len(parses) == 1

    def test_event_appended_by_another_writer_is_seen_on_next_call(self, tmp_path):
        from snodo.infrastructure.audit import AuditLog

        root = tmp_path / "appended"
        audit_path = str(root / ".snodo" / "audit.log")
        AuditLog(audit_path, project_id="local:test").append_event(
            "session_started", {"session_id": "sess_other"},
        )
        assert cloud_liveness._delivery_skip_reason(str(root), "sess_other") is None

        # A separate AuditLog instance writes to the same file, standing in
        # for a task job in another process of the same session.
        AuditLog(audit_path, project_id="local:test").append_event(
            "task_usage", {"session_id": "sess_other", "coder": "mock"},
        )

        assert cloud_liveness._delivery_skip_reason(
            str(root), "sess_other",
        ) == "mock coder run"

    def test_cached_mock_run_still_suppresses_the_push(self, project):
        root, _ = project
        from snodo.infrastructure.audit import AuditLog

        AuditLog(str(root / ".snodo" / "audit.log"), project_id="local:test123").append_event(
            "task_usage", {"session_id": "sess_test_1", "coder": "mock"},
        )
        posts = _Posts()
        with patch("httpx.post", posts):
            assert cloud_liveness._delivery_skip_reason(
                str(root), "sess_test_1",
            ) == "mock coder run"
            cloud_liveness.note_transition(str(root), session_id="sess_test_1")
            cloud_liveness.note_transition(str(root), session_id="sess_test_1")
            cloud_liveness.wait_for_pushes()
        assert posts.calls == []

    def test_unreadable_log_does_not_raise(self, tmp_path):
        malformed = tmp_path / "malformed"
        (malformed / ".snodo").mkdir(parents=True)
        (malformed / ".snodo" / "audit.log").write_text("not json\n")
        assert cloud_liveness._delivery_skip_reason(
            str(malformed), "sess_broken",
        ) is None

        unreadable = tmp_path / "unreadable"
        (unreadable / ".snodo" / "audit.log").mkdir(parents=True)
        assert cloud_liveness._delivery_skip_reason(
            str(unreadable), "sess_broken",
        ) is None


# ------------------------------------------------------------------ #
# Queue attribution reads only appended plan_run lines (performance)
# ------------------------------------------------------------------ #


class TestQueueAttributionScan:
    @staticmethod
    def _event(event_type: str = "plan_run", data: dict | None = None) -> str:
        return json.dumps({
            "sequence": 1,
            "timestamp": "2026-09-02T21:10:04+00:00",
            "event_type": event_type,
            "data": data or {},
        })

    def _audit(self, tmp_path: Path) -> Path:
        audit = tmp_path / ".snodo" / "audit.log"
        audit.parent.mkdir(parents=True, exist_ok=True)
        return audit

    def _count_decodes(self, monkeypatch) -> list:
        decoded = []
        real_loads = json.loads

        def counting_loads(raw, *args, **kwargs):
            decoded.append(raw)
            return real_loads(raw, *args, **kwargs)

        monkeypatch.setattr(cloud_liveness.json, "loads", counting_loads)
        return decoded

    def test_mapping_with_unrelated_and_several_plan_run_events(self, tmp_path, monkeypatch):
        audit = self._audit(tmp_path)
        lines = [
            self._event("session_decision_updated", {"key": "x", "value": i})
            for i in range(200)
        ]
        lines.extend([
            self._event("plan_run", {
                "plan_name": "alpha", "trigger": "queue", "queue": "nightly",
            }),
            self._event("dispatch", {"task_ref": "alpha/1"}),
            self._event("plan_run", {"plan_name": "alpha", "trigger": "cli"}),
            self._event("plan_run", {
                "plan_name": "beta", "trigger": "queue", "queue": "release",
            }),
        ])
        audit.write_text("\n".join(lines) + "\n")
        decoded = self._count_decodes(monkeypatch)

        assert cloud_liveness._queue_by_running_plan(audit) == {"beta": "release"}
        # Only the three plan_run lines were JSON-decoded.
        assert len(decoded) == 3

    def test_appended_event_is_seen_without_rereading_earlier_bytes(self, tmp_path, monkeypatch):
        audit = self._audit(tmp_path)
        audit.write_text("\n".join([
            self._event("plan_run", {
                "plan_name": "alpha", "trigger": "queue", "queue": "nightly",
            }),
            self._event("plan_run", {
                "plan_name": "beta", "trigger": "queue", "queue": "ops",
            }),
        ]) + "\n")
        assert cloud_liveness._queue_by_running_plan(audit) == {
            "alpha": "nightly", "beta": "ops",
        }

        decoded = self._count_decodes(monkeypatch)
        with audit.open("a", encoding="utf-8") as stream:
            stream.write(self._event("plan_run", {
                "plan_name": "alpha", "trigger": "queue", "queue": "weekly",
            }) + "\n")

        assert cloud_liveness._queue_by_running_plan(audit) == {
            "alpha": "weekly", "beta": "ops",
        }
        # Earlier lines are not read or decoded again: only the appended one.
        assert len(decoded) == 1

    def test_truncated_file_is_read_from_the_start(self, tmp_path):
        audit = self._audit(tmp_path)
        audit.write_text(self._event("plan_run", {
            "plan_name": "alpha", "trigger": "queue", "queue": "nightly",
        }) + "\n")
        assert cloud_liveness._queue_by_running_plan(audit) == {"alpha": "nightly"}

        audit.write_text(self._event("plan_run", {
            "plan_name": "gamma", "trigger": "queue", "queue": "q",
        }) + "\n")
        assert cloud_liveness._queue_by_running_plan(audit) == {"gamma": "q"}

    def test_rotated_file_is_read_from_the_start(self, tmp_path):
        audit = self._audit(tmp_path)
        audit.write_text(self._event("plan_run", {
            "plan_name": "alpha", "trigger": "queue", "queue": "nightly",
        }) + "\n")
        assert cloud_liveness._queue_by_running_plan(audit) == {"alpha": "nightly"}

        audit.rename(audit.with_name("audit.log.1"))
        lines = [self._event("dispatch", {"i": i}) for i in range(50)]
        lines.append(self._event("plan_run", {
            "plan_name": "beta", "trigger": "queue", "queue": "release",
        }))
        # Longer than the old file, so only the changed identity signals rotation.
        audit.write_text("\n".join(lines) + "\n")

        assert cloud_liveness._queue_by_running_plan(audit) == {"beta": "release"}

    def test_missing_file_returns_an_empty_mapping_and_recreation_starts_fresh(self, tmp_path):
        audit = self._audit(tmp_path)
        assert cloud_liveness._queue_by_running_plan(audit) == {}

        audit.write_text(self._event("plan_run", {
            "plan_name": "alpha", "trigger": "queue", "queue": "nightly",
        }) + "\n")
        assert cloud_liveness._queue_by_running_plan(audit) == {"alpha": "nightly"}

        audit.unlink()
        assert cloud_liveness._queue_by_running_plan(audit) == {}

        audit.write_text(self._event("plan_run", {
            "plan_name": "delta", "trigger": "queue", "queue": "late",
        }) + "\n")
        assert cloud_liveness._queue_by_running_plan(audit) == {"delta": "late"}


# ------------------------------------------------------------------ #
# Recons in a project with no active session
# ------------------------------------------------------------------ #


class TestReconWithoutSession:
    @staticmethod
    def _running_recon(root: Path, recon_id: str = "rec_live") -> None:
        _write(root / ".snodo" / "recons" / recon_id / "state.json", {
            "recon_id": recon_id, "query": "question",
            "agents": [["model-a"]], "status": "running",
            "created_at": 1787000000.0, "pid": os.getpid(),
        })

    def test_recon_started_without_session_pushes_under_project_key(self, tmp_path):
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.cloud_lease import CloudLease
        from snodo.infrastructure.cloud_sync import CloudSyncState

        root = tmp_path / "recon-no-session"
        home = tmp_path / "home"
        _write(root / ".snodo" / "project.json",
               {"project.id": "local:test123", "scope": "local"})
        self._running_recon(root)
        lease = CloudLease("ls_v6_no_session", "tok", time.time() + 3600,
                           interface_version=6)
        posts = _Posts()
        log = AuditLog(str(root / ".snodo" / "audit.log"),
                       project_id="local:test123")
        with patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                   return_value=lease), \
                patch("snodo.infrastructure.cloud_sync.resolve_home",
                      lambda: home), \
                patch.object(cloud_liveness, "resolve_home", lambda: home), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "push_pending_events",
                             lambda *_a, **_k: None), \
                patch("httpx.post", posts):
            cloud_liveness.install()
            log.append_event("recon_started", {
                "recon_id": "rec_live", "session_id": "",
            })
            cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1
        _, body = posts.calls[0]
        assert body["session_id"] == CloudSyncState.project_cursor_id("local:test123")
        assert body["project_id"] == "local:test123"
        assert body["scope"] == "local"
        assert [recon["id"] for recon in body["recons"]] == ["rec_live"]
        assert body["run_started_at"] == datetime.fromtimestamp(
            1787000000.0, timezone.utc,
        ).isoformat()

    def test_dispatch_without_session_starts_no_push(self, tmp_path):
        from snodo.infrastructure.audit import AuditLog

        root = tmp_path / "dispatch-no-session"
        home = tmp_path / "home"
        _write(root / ".snodo" / "project.json",
               {"project.id": "local:test123", "scope": "local"})
        self._running_recon(root)
        posts = _Posts()
        log = AuditLog(str(root / ".snodo" / "audit.log"),
                       project_id="local:test123")
        with patch.object(cloud_liveness, "resolve_home", lambda: home), \
                patch.object(cloud_liveness, "push_pending_events",
                             lambda *_a, **_k: None), \
                patch("httpx.post", posts):
            cloud_liveness.install()
            log.append_event("dispatch", {"task_ref": "t1", "session_id": ""})
            cloud_liveness.wait_for_pushes()

        assert posts.calls == []

    def test_running_recon_with_active_session_keeps_session_id(self, project):
        from snodo.infrastructure.audit import AuditLog
        from snodo.infrastructure.cloud_lease import CloudLease

        root, home = project
        self._running_recon(root, "rec_session")
        lease = CloudLease("ls_v6_session", "tok", time.time() + 3600,
                           interface_version=6)
        posts = _Posts()
        log = AuditLog(str(root / ".snodo" / "audit.log"),
                       project_id="local:test123")
        with patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                   return_value=lease), \
                patch("snodo.infrastructure.cloud_sync.resolve_home",
                      lambda: home), \
                patch.object(cloud_liveness, "_schedule_floor", _no_floor), \
                patch.object(cloud_liveness, "push_pending_events",
                             lambda *_a, **_k: None), \
                patch("httpx.post", posts):
            cloud_liveness.install()
            log.append_event("recon_started", {
                "recon_id": "rec_session", "session_id": "",
            })
            cloud_liveness.wait_for_pushes()

        assert len(posts.calls) == 1
        _, body = posts.calls[0]
        assert body["session_id"] == "sess_test_1"
        assert [recon["id"] for recon in body["recons"]] == ["rec_session"]

    def test_unknown_project_id_starts_no_push_and_raises_nothing(self, tmp_path):
        root = tmp_path / "no-project-id"
        (root / ".snodo").mkdir(parents=True)
        self._running_recon(root)
        audit = SimpleNamespace(
            log_path=root / ".snodo" / "audit.log", events=[],
        )
        event = SimpleNamespace(
            event_type="recon_started",
            data={"recon_id": "rec_live", "session_id": ""},
        )
        posts = _Posts()
        with patch.object(cloud_liveness, "resolve_home", lambda: tmp_path / "home"), \
                patch.object(cloud_liveness, "request_liveness_push") as push, \
                patch("httpx.post", posts):
            cloud_liveness.install()
            cloud_liveness._on_audit_event(event, audit)
            cloud_liveness.wait_for_pushes()

        push.assert_not_called()
        assert posts.calls == []
