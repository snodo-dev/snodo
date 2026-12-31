"""Tests for the dashboard liveness facts (Tasks and Jobs panes).

FILE: tests/dashboard/test_liveness.py

The cockpit's Tasks and Jobs panes answer the operator's real question — is
this still alive, and how long has it been in the phase it is in — from what
the engine already records (.snodo/audit.log, .snodo/tasks/<id>/state.json,
.snodo/jobs/<id>/state.json). These tests pin the contract that makes that
safe next to a running process:

- the panes render from fixture state on disk with no engine running,
- a partially written state file or a torn audit tail is tolerated, never
  fatal to the screen,
- reading never takes a lock (flock) that a concurrent append would block on,
- a finished task whose state file still says running is not presented as live,
- a foreground run records its pid in the task state file at start, so
  liveness is answerable the same way it already is for a job.
"""

import fcntl
import inspect
import json
import os
import subprocess
import sys
import time
from datetime import datetime, UTC

import pytest

from snodo.dashboard import liveness
from snodo.dashboard.liveness import (
    RunRow,
    collect_snapshot,
    fmt_age,
    fmt_when,
    in_place_blind,
    is_stale,
    liveness_text,
    read_json_state,
    tail_audit_events,
)
from snodo.dashboard.providers import DashboardDataProvider
from snodo.dashboard.snapshot_tiles import header_state


def _stamp(ts: float) -> str:
    """The wall-clock stamp a pane shows for an epoch value within a day of now."""
    return datetime.fromtimestamp(ts, UTC).strftime("%H:%M")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path):
    """An initialized project root with empty tasks/ and jobs/ dirs."""
    snodo = tmp_path / ".snodo"
    (snodo / "tasks" / "task_alpha").mkdir(parents=True)
    (snodo / "jobs" / "j_alpha").mkdir(parents=True)
    return tmp_path


def _audit_line(seq, event_type, task_ref, ts, **data):
    payload = {
        "sequence": seq,
        "timestamp": datetime.fromtimestamp(ts, UTC).isoformat(),
        "event_type": event_type,
        "project_id": "p_test",
        "data": {"op": event_type, "task_ref": task_ref, **data},
        "previous_hash": "0" * 64,
        "event_hash": "1" * 64,
    }
    return json.dumps(payload)


def _write_audit(root, lines):
    (root / ".snodo" / "audit.log").write_text("".join(line + "\n" for line in lines))


def _write_task_state(root, task_id, state):
    d = root / ".snodo" / "tasks" / task_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(state))


def _write_job_state(root, job_id, state, task_id="task_alpha"):
    d = root / ".snodo" / "jobs" / job_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(state))
    (d / "task.json").write_text(json.dumps({"task_id": task_id, "description": "wrapped"}))


@pytest.fixture
def snapshot_project(project):
    """Fixture state mid-run: pre-validated, coder dispatched, two calls landed."""
    now = time.time()
    _write_audit(project, [
        _audit_line(0, "transition", "task_alpha", now - 900, from_mode="producer", to_mode="producer"),
        _audit_line(1, "validate", "task_alpha", now - 800, phase="pre_execute", outcome="passed"),
        _audit_line(2, "dispatch", "task_alpha", now - 600, coder="litellm"),
    ])
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha",
        "description": "add the monitor",
        "status": "running",
        "started_at": now - 900,
        "pid": os.getpid(),
        "usage": [
            {"timestamp": now - 300, "role": "coder", "model": "gpt-4o",
             "cost": 0.02, "total_tokens": 500, "duration_ms": 4200},
            {"timestamp": now - 60, "role": "coder", "model": "gpt-4o",
             "cost": 0.03, "total_tokens": 800, "duration_ms": 5100},
        ],
    })
    return project


# ---------------------------------------------------------------------------
# 1. The panes render from fixture state on disk, no engine running
# ---------------------------------------------------------------------------


def test_snapshot_assembles_phase_and_idle(snapshot_project):
    snap = collect_snapshot(str(snapshot_project))
    rows = {r.run_id: r for r in snap["runs"]}
    row = rows["task_alpha"]
    # last sign of life is the newest usage record
    assert row.idle_seconds(snap["now"]) == pytest.approx(60.0, abs=1.0)
    # two consecutive coder calls are one phase, running since the first
    phase, since = row.phase_group(snap["now"])
    assert phase == "execute"
    assert snap["now"] - since == pytest.approx(300.0, abs=1.0)
    assert row.usage_records == 2
    assert row.cost_total == pytest.approx(0.05)
    assert row.alive() is True  # pid == this test process


def test_snapshot_coder_hints_are_indexed_from_audit_tail(project):
    now = time.time()
    for task_id in ("task_alpha", "task_beta", "task_gamma"):
        _write_task_state(project, task_id, {
            "task_id": task_id, "status": "running", "started_at": now, "usage": [],
        })
    _write_audit(project, [
        _audit_line(0, "dispatch", "task_alpha", now - 40, coder="old-coder"),
        _audit_line(1, "dispatch", "task_beta", now - 30, coder="beta-coder"),
        _audit_line(2, "dispatch", "task_missing", now - 20, coder="no-directory-coder"),
        _audit_line(3, "dispatch", "task_alpha", now - 10, coder="latest-coder"),
    ])

    rows = {row.run_id: row for row in collect_snapshot(str(project))["runs_all"]}

    assert rows["task_alpha"].coder_hint == "latest-coder"
    assert rows["task_beta"].coder_hint == "beta-coder"
    assert rows["task_gamma"].coder_hint == ""


def test_provider_liveness_cells(snapshot_project):
    """The pane cells answer the operator's questions at a glance."""
    provider = DashboardDataProvider(str(snapshot_project))
    row = provider.get_task_liveness("task_alpha")
    assert row is not None
    now = provider.get_liveness_snapshot()["now"]
    phase, started, ran, last, cost = provider.liveness_cells(row)
    assert "execute" in phase
    # when the run began, as a wall-clock stamp — not an age
    assert started == _stamp(row.started_at)
    # how long it has taken so far: start to now for a live record
    assert row.duration_seconds(now) == pytest.approx(900.0, abs=2.0)
    assert ran == fmt_age(row.duration_seconds(now))
    assert ran != "1m00s"  # not the old idle number, which repeated itself
    # when it last moved, coloured by how long it has been silent (60s -> yellow)
    assert last == f"[yellow]{_stamp(row.last_moved())}[/]"
    assert "$0.0500" in cost


def test_row_renders_known_start_run_and_last_moved(project):
    """A finished record with a known start and last sign of life renders the
    start, the run's duration and the moment it last moved, exactly.

    The clock is pinned to a whole second: an ISO round-trip of a fractional
    stamp can land a hair below the arithmetic difference, and a duration
    printed to the second must not hinge on that.
    """
    base = float(int(time.time()))
    _write_audit(project, [
        _audit_line(0, "dispatch", "task_alpha", base - 3600, coder="litellm"),
        _audit_line(1, "task_complete", "task_alpha", base - 600),
    ])
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "completed",
        "started_at": base - 3600, "usage": [],
    })
    provider = DashboardDataProvider(str(project))
    row = provider.get_task_liveness("task_alpha")
    assert row is not None
    # terminal record: the run lasted from its start to its last sign of life
    assert row.duration_seconds(provider.get_liveness_snapshot()["now"]) == pytest.approx(3000.0)
    _phase, started, ran, last, _cost = provider.liveness_cells(row)
    assert started == _stamp(base - 3600)
    assert ran == "50m00s"
    assert _stamp(base - 600) in last  # styled by silence, stamped by time


def test_provider_liveness_rows_include_jobs(snapshot_project):
    now = time.time()
    _write_job_state(snapshot_project, "j_alpha", {
        "status": "running", "pid": os.getpid(), "started_at": now - 60,
        "usage": [{"timestamp": now - 5, "role": "coder", "model": "gpt-4o",
                   "cost": 0.10, "total_tokens": 400, "duration_ms": 900}],
    })
    provider = DashboardDataProvider(str(snapshot_project))
    job = provider.get_job_liveness("j_alpha")
    assert job is not None
    assert job.kind == "job"
    assert job.linked_ref == "task_alpha"
    assert job.alive() is True


def test_snapshot_dead_pid_is_visible(project):
    now = time.time()
    _write_audit(project, [_audit_line(0, "validate", "task_alpha", now - 30, phase="pre_execute")])
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 300,
        "pid": 999_999_999,  # near-certainly nonexistent
        "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert row.status == "running"
    assert row.alive() is False
    provider = DashboardDataProvider(str(project))
    # The pane's old "Alive?" column is gone; its fact now rides on Status, so
    # a record whose process is gone is never shown as simply running.
    assert "DEAD" in provider.status_cell(row.status, row)


def test_snapshot_missing_pid_is_honestly_unknown(project):
    """A task started before pids were recorded cannot answer liveness — say so."""
    now = time.time()
    _write_task_state(project, "task_legacy", {
        "task_id": "task_legacy", "status": "running", "started_at": now - 10,
        "usage": [{"timestamp": now - 5, "role": "coder", "model": "gpt-4o",
                   "cost": 0.01, "total_tokens": 100, "duration_ms": 100}],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_legacy"]
    assert row.pid is None
    assert row.alive() is None
    provider = DashboardDataProvider(str(project))
    assert "pid not recorded" in provider.status_cell(row.status, row)
    assert "pid not recorded" in liveness_text(row)


def test_blind_coder_phase_says_so(project):
    """ADR 034 window: dispatched coder with no usage record yet is blind, not stalled."""
    now = time.time()
    _write_audit(project, [
        _audit_line(0, "validate", "task_alpha", now - 400, phase="pre_execute"),
        _audit_line(1, "token_consumed", "task_alpha", now - 399),
    ])
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 400,
        "pid": os.getpid(), "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert row.phase_group(snap["now"])[0] == "execute"
    assert in_place_blind(row, snap["now"]) is True
    provider = DashboardDataProvider(str(project))
    assert "blind" in provider.liveness_cells(row)[0]
    assert "ADR 034" in provider.liveness_cells(row)[0]


# ---------------------------------------------------------------------------
# 2. Partially written state is tolerated, never fatal
# ---------------------------------------------------------------------------


def test_partial_state_file_tolerated(project):
    now = time.time()
    _write_task_state(project, "task_alpha", {"task_id": "task_alpha", "status": "running",
                                              "started_at": now, "usage": []})
    job = project / ".snodo" / "jobs" / "j_alpha"
    job.mkdir(parents=True, exist_ok=True)
    (job / "state.json").write_text('{"status": "runn')  # truncated mid-write
    snap = collect_snapshot(str(project))  # must not raise
    rows = {r.run_id: r for r in snap["runs"]}
    assert rows["j_alpha"].state_readable is False
    assert any("unreadable" in n for n in snap["notes"])


def test_read_json_state_returns_none_on_garbage(tmp_path):
    p = tmp_path / "state.json"
    p.write_text('{"a": ')
    assert read_json_state(p) is None
    assert read_json_state(tmp_path / "missing.json") is None


def test_torn_audit_tail_tolerated(snapshot_project):
    """A half-written trailing audit line (mid-append) is skipped, not fatal."""
    log = snapshot_project / ".snodo" / "audit.log"
    with open(log, "a") as f:
        f.write('{"sequence": 9, "timestamp": "20')  # engine mid-append
    events, notes = tail_audit_events(log)
    assert [e["sequence"] for e in events] == [0, 1, 2]
    assert any("in-flight" in n for n in notes)
    snap = collect_snapshot(str(snapshot_project))  # the whole path stays alive
    assert snap["runs"]


def test_malformed_audit_line_counted_not_fatal(snapshot_project):
    log = snapshot_project / ".snodo" / "audit.log"
    lines = log.read_text().splitlines()
    lines.insert(1, "this is not json at all")
    log.write_text("\n".join(lines) + "\n")
    events, notes = tail_audit_events(log)
    assert len(events) == 3
    assert any("malformed" in n for n in notes)


# ---------------------------------------------------------------------------
# 3. Reading never acquires a lock that would block a concurrent append
# ---------------------------------------------------------------------------

_LOCK_HOLDER = """
import fcntl, sys, time
path = sys.argv[1]
f = open(path, "a")
fcntl.flock(f.fileno(), fcntl.LOCK_EX)
print("locked", flush=True)
time.sleep(float(sys.argv[2]))
"""


def test_reader_does_not_use_flock():
    """A dashboard that flocks would stall the run it watches. It must not.

    Behavioral tests below prove the property; this one pins the mechanism:
    the module never references flock at all.
    """
    source = inspect.getsource(liveness)
    assert "flock(" not in source
    assert "import fcntl" not in source


def test_reads_succeed_while_a_writer_holds_the_exclusive_lock(snapshot_project):
    """Engine-style append under LOCK_EX must not block (nor be blocked by) the reader."""
    snodo = snapshot_project / ".snodo"
    holder = subprocess.Popen(
        [sys.executable, "-c", _LOCK_HOLDER, str(snodo / "audit.log"), "5"],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        start = time.monotonic()
        snap = collect_snapshot(str(snapshot_project))
        assert time.monotonic() - start < 2.0
        assert snap["runs"], "snapshot should still read everything"
        # And the writer's exclusive lock is still exclusively held — the
        # reader neither broke it nor queued behind it.
        probe = open(snodo / "audit.log", "a")
        with pytest.raises(BlockingIOError):
            fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        probe.close()
    finally:
        holder.terminate()
        holder.wait(timeout=5)


def test_continuous_reading_never_stalls_a_writing_engine(tmp_path):
    """Interleave a real writer with continuous snapshot reads for ~3s.

    The engine's append path waits at most ``_LOCK_TIMEOUT`` (10s) for its
    exclusive lock and then refuses to write — so if the reader ever shared a
    lock with the writer, this loop is where a run would visibly stall.
    """
    from snodo.infrastructure.audit import AuditLog

    snodo = tmp_path / ".snodo"
    (snodo / "tasks" / "task_alpha").mkdir(parents=True)
    log = snodo / "audit.log"
    audit = AuditLog(str(log), project_id="p_test")
    _write_task_state(tmp_path, "task_alpha", {
        "task_id": "task_alpha", "status": "running",
        "started_at": time.time(), "pid": os.getpid(), "usage": [],
    })

    deadline = time.monotonic() + 3.0
    appends = 0
    reads = 0
    while time.monotonic() < deadline:
        started = time.monotonic()
        audit.append_event("validate", {"op": "validate", "task_ref": "task_alpha",
                                        "phase": "pre_execute"})
        assert time.monotonic() - started < 5.0, "append stalled — reader is holding a lock"
        appends += 1
        collect_snapshot(str(tmp_path))
        reads += 1
    assert appends >= 3 and reads >= 3
    assert audit.verify_chain()


def test_writer_can_still_lock_after_a_read(snapshot_project):
    """After collect_snapshot returns, an append must acquire LOCK_EX at once.

    A reader that left a shared lock held (or never released) would make this
    block; the engine's append path waits at most 10s and then refuses to
    write, so a sticky reader would surface as a stalled or failed run.
    """
    collect_snapshot(str(snapshot_project))
    log = snapshot_project / ".snodo" / "audit.log"
    with open(log, "a") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # must not block
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def test_task_state_reads_dont_touch_the_state_lock_file(snapshot_project):
    """Engine state writes flock .state.json.lock; the reader must not block on it."""
    lock = snapshot_project / ".snodo" / "tasks" / "task_alpha" / ".state.json.lock"
    lock.touch()
    holder = subprocess.Popen(
        [sys.executable, "-c", _LOCK_HOLDER, str(lock), "5"],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        start = time.monotonic()
        snap = collect_snapshot(str(snapshot_project))
        assert time.monotonic() - start < 2.0
        assert any(r.run_id == "task_alpha" for r in snap["runs"])
    finally:
        holder.terminate()
        holder.wait(timeout=5)


# ---------------------------------------------------------------------------
# 4. The dashboard is a pure reader — it appears nowhere in the chain
# ---------------------------------------------------------------------------


def test_dashboard_writes_nothing(snapshot_project):
    """No audit event, no new file, no modified byte: the chain never sees it."""
    state_before = {
        p: (p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(snapshot_project.rglob("*")) if p.is_file()
    }
    log = snapshot_project / ".snodo" / "audit.log"
    lines_before = len(log.read_text().splitlines())

    provider = DashboardDataProvider(str(snapshot_project))
    provider.get_liveness_rows()
    provider.get_liveness_notes()

    # The chain grew by nothing: the dashboard observes and does not appear.
    assert len(log.read_text().splitlines()) == lines_before
    state_after = {
        p: (p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(snapshot_project.rglob("*")) if p.is_file()
    }
    assert state_after == state_before


# ---------------------------------------------------------------------------
# 5. A finished task whose state file still says running is not presented live
# ---------------------------------------------------------------------------


def test_finished_task_with_stale_running_state_is_stale(project):
    """Days-old finished work must be named stale, never presented as running."""
    now = time.time()
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running",  # never updated to completed
        "started_at": now - 3 * 86400, "pid": 999_999_999, "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert row.status == "running"
    assert row.alive() is False
    assert is_stale(row, snap["now"]) is True
    provider = DashboardDataProvider(str(project))
    assert provider.is_stale_row(row) is True


def test_recent_silent_running_task_is_not_stale(project):
    """A live run can be silent for a while (e.g. a long coder turn) — not stale."""
    now = time.time()
    _write_audit(project, [_audit_line(0, "dispatch", "task_alpha", now - 120, coder="litellm")])
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 200,
        "pid": os.getpid(), "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert is_stale(row, snap["now"]) is False


def test_live_pid_beats_a_silent_state_file(project):
    """A recently started run with a live pid stays live without markers."""
    now = time.time()
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 3600,
        "pid": os.getpid(), "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert row.alive() is True
    assert is_stale(row, snap["now"]) is False


def test_bare_pid_only_keeps_a_recently_started_run_live(project):
    """A bare pid can be reused, so age limits its liveness evidence."""
    now = time.time()
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 3600,
        "pid": os.getpid(), "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert row.alive() is True
    assert is_stale(row, snap["now"]) is False


def test_old_bare_live_pid_does_not_count_in_header(project, monkeypatch):
    now = time.time()
    monkeypatch.setattr(liveness, "pid_alive", lambda _pid: True)
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 30 * 86400,
        "pid": 83078, "usage": [],
    })
    snap = collect_snapshot(str(project), now=now)
    row = next(r for r in snap["runs_all"] if r.run_id == "task_alpha")
    assert is_stale(row, now) is True
    assert header_state(snap) == {"label": "Idle", "detail": "No tasks are running"}


def test_reused_pid_with_old_activity_is_stale(project, monkeypatch):
    now = time.time()
    monkeypatch.setattr(liveness, "process_identity_matches", lambda *args: False)
    _write_job_state(project, "j_reused", {
        "status": "running", "started_at": now - 3600, "pid": os.getpid(),
        "process_started_at": now - 3600, "process_host": "old-host", "usage": [],
    })
    row = next(r for r in collect_snapshot(str(project), now=now)["runs"] if r.run_id == "j_reused")
    assert is_stale(row, now) is True


def test_recorded_process_identity_and_legacy_pid_are_live(project, monkeypatch):
    now = time.time()
    monkeypatch.setattr(liveness, "process_identity_matches", lambda *args: True)
    _write_job_state(project, "j_live_identity", {
        "status": "running", "started_at": now - 3600, "pid": os.getpid(),
        "process_started_at": now - 3600, "process_host": "this-host", "usage": [],
    })
    identity_row = next(r for r in collect_snapshot(str(project), now=now)["runs"]
                        if r.run_id == "j_live_identity")
    identity_row.started_at = now - 30 * 86400
    assert is_stale(identity_row, now) is False

    monkeypatch.setattr(liveness, "process_identity_matches", lambda *args: None)
    _write_job_state(project, "j_legacy", {
        "status": "running", "started_at": now - 3600, "pid": os.getpid(), "usage": [],
    })
    legacy_row = next(r for r in collect_snapshot(str(project), now=now)["runs"]
                      if r.run_id == "j_legacy")
    assert is_stale(legacy_row, now) is False


def test_active_session_current_task_is_not_a_liveness_signal(project):
    """The session's current_task is set at run start and never cleared, so it
    must NOT rescue a stale record — that would reproduce the very bug where
    days-old finished work appears live."""
    now = time.time()
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 3 * 86400,
        "pid": 999_999_999, "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert is_stale(row, snap["now"]) is True


def test_terminal_status_is_never_stale(project):
    """A completed/failed record is settled, not stale — different category."""
    now = time.time()
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "completed", "started_at": now - 3 * 86400,
        "pid": 999_999_999, "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["task_alpha"]
    assert row.is_terminal() is True
    assert is_stale(row, snap["now"]) is False


def test_queued_job_is_not_stale(project):
    """A queued job has no pid and no markers yet — it is waiting, not stale."""
    now = time.time()
    _write_job_state(project, "j_alpha", {
        "status": "queued", "pid": None, "started_at": None,
        "created_at": now - 3 * 86400, "usage": [],
    })
    snap = collect_snapshot(str(project))
    row = {r.run_id: r for r in snap["runs"]}["j_alpha"]
    assert row.status == "queued"
    assert is_stale(row, snap["now"]) is False


# ---------------------------------------------------------------------------
# 6. A foreground run records its pid in the task state file at start
# ---------------------------------------------------------------------------


def test_foreground_run_records_pid(tmp_path, monkeypatch):
    """`snodo run` must leave liveness on disk, same as a job's wrapper does."""
    from snodo.cli.commands.run_cmd import _record_task_start

    (tmp_path / ".snodo").mkdir()
    _record_task_start(str(tmp_path), "task_alpha", "do the thing")
    state = json.loads((tmp_path / ".snodo" / "tasks" / "task_alpha" / "state.json").read_text())
    assert state["pid"] == os.getpid()
    assert state["status"] == "running"
    assert state["started_at"]


def test_dashboard_uses_recorded_pid_for_liveness(tmp_path):
    """End to end: run records pid -> dashboard answers alive/DEAD from it."""
    from snodo.cli.commands.run_cmd import _record_task_start

    (tmp_path / ".snodo").mkdir()
    _record_task_start(str(tmp_path), "task_alpha", "do the thing")
    provider = DashboardDataProvider(str(tmp_path))
    row = provider.get_task_liveness("task_alpha")
    assert row is not None
    assert row.pid == os.getpid()
    assert row.alive() is True


# ---------------------------------------------------------------------------
# Phase mapping (marker -> the phase it started)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("label,phase", [
    ("validate:pre_execute", "execute"),
    ("coder", "execute"),
    ("dispatch", "post-validate"),
    ("validate:post_execute", "route"),
    ("post_validation_route", "route"),
    ("validator:quality", "validate"),
    ("halt", "halted"),
    ("transition", "transition"),
])
def test_marker_phase_mapping(label, phase):
    assert liveness._phase_for(label) == phase


def test_dual_written_usage_is_flagged(project):
    """A job and its task both carry the same usage records — the view says so.

    ``usage_tracker`` appends each LLM call to both the job's and the task's
    state.json, so the two rows each show a complete cost. Readable as a
    running total that would double-count; the notes flag the pairing.
    """
    now = time.time()
    record = {"timestamp": now - 5, "role": "coder", "model": "gpt-4o",
              "cost": 0.10, "total_tokens": 400, "duration_ms": 900}
    _write_task_state(project, "task_alpha", {
        "task_id": "task_alpha", "status": "running", "started_at": now - 60,
        "pid": os.getpid(), "usage": [record],
    })
    _write_job_state(project, "j_alpha", {
        "status": "running", "pid": os.getpid(), "started_at": now - 60, "usage": [record],
    })
    snap = collect_snapshot(str(project))
    assert any("dual-written" in n for n in snap["notes"])


def test_terminal_row_without_a_marker_has_no_invented_duration():
    """A finished record that never showed an end reads as unknown, not as zero."""
    now = time.time()
    row = RunRow(
        kind="task", run_id="task_y", description="", status="completed",
        pid=None, started_at=now - 500, markers=[],
    )
    assert row.last_moved() is None
    assert row.duration_seconds(now) is None
    live = RunRow(
        kind="task", run_id="task_z", description="", status="running",
        pid=None, started_at=now - 500, markers=[],
    )
    assert live.duration_seconds(now) == pytest.approx(500.0)


def test_runrow_idle_and_cost():
    now = time.time()
    row = RunRow(
        kind="task", run_id="task_x", description="", status="running",
        pid=None, started_at=now - 100,
        markers=[liveness.PhaseMarker(ts=now - 30, source="usage", label="coder")],
        usage_records=1, cost_total=0.5,
    )
    assert row.idle_seconds(now) == pytest.approx(30.0)
    assert fmt_age(30) == "30s"


# ---------------------------------------------------------------------------
# 7. The cockpit panes render from fixture state, no engine running
# ---------------------------------------------------------------------------


def _cockpit_fixture(tmp_path, monkeypatch):
    """Fixture state on disk: a session, a wave, a task, a job, an audit tail."""
    snodo = tmp_path / ".snodo"
    (snodo / "tasks" / "task_alpha").mkdir(parents=True)
    (snodo / "jobs" / "j_alpha").mkdir(parents=True)
    (snodo / "plans" / "main").mkdir(parents=True)
    now = time.time()
    _write_audit(tmp_path, [
        _audit_line(0, "validate", "task_alpha", now - 800, phase="pre_execute", outcome="passed"),
        _audit_line(1, "dispatch", "task_alpha", now - 600, coder="litellm"),
    ])
    _write_task_state(tmp_path, "task_alpha", {
        "task_id": "task_alpha", "description": "add liveness", "status": "running",
        "started_at": now - 900, "pid": os.getpid(),
        "usage": [{"timestamp": now - 60, "role": "coder", "model": "gpt-4o",
                   "cost": 0.03, "total_tokens": 800, "duration_ms": 5100}],
    })
    _write_job_state(tmp_path, "j_alpha", {
        "status": "running", "pid": os.getpid(), "started_at": now - 60,
        "usage": [{"timestamp": now - 5, "role": "coder", "model": "gpt-4o",
                   "cost": 0.10, "total_tokens": 400, "duration_ms": 900}],
    })
    (snodo / "jobs" / "j_alpha" / "stdout.log").write_text("building\n")
    (snodo / "jobs" / "j_alpha" / "stderr.log").write_text("")
    (snodo / "wave.json").write_text(json.dumps(
        [{"wave_id": "w_0001", "feature_description": "liveness", "task_ids": ["task_alpha"]}]
    ))
    (snodo / "plans" / "main" / "status.json").write_text(json.dumps({
        "tasks": {"task_alpha": {"status": "in_progress", "parent_task_ref": None, "depth": 0}}
    }))

    # An isolated home so the session manager writes nowhere real.
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    from snodo.infrastructure.session import SessionManager
    mgr = SessionManager()
    sess = mgr.create_session("producer", str(tmp_path))
    mgr.set_current_task(sess.session_id, "task_alpha")
    (snodo / "state.json").write_text(json.dumps({
        "current_mode": "producer",
        "active_session": {"producer": sess.session_id},
        "metadata": {},
    }))
    return tmp_path






# ---------------------------------------------------------------------------
# 8. The keystroke path reads a tail, not the whole record
# ---------------------------------------------------------------------------


def _grow_audit_log(root, n):
    """Append *n* events so a full-chain read would scale with the log size."""
    lines = []
    now = time.time()
    for i in range(3, 3 + n):
        lines.append(_audit_line(i, "validate", "task_alpha", now - i, phase="post_execute"))
    with open(root / ".snodo" / "audit.log", "a") as f:
        f.write("".join(line + "\n" for line in lines))


def _log_plain(log_pane):
    return "\n".join(strip.text for strip in log_pane.lines)












# ---------------------------------------------------------------------------
# 8. When it happened: started / ran / last moved, and the order they read in
# ---------------------------------------------------------------------------


def _timing_project(tmp_path, monkeypatch, plan_tasks, states):
    """A session whose plan lists *plan_tasks*, with *states* on disk per task.

    ``states`` maps a task id to the dict written as its ``state.json``; a task
    deliberately left out has no record on disk at all — the shape a started_at
    -less record takes.
    """
    snodo = tmp_path / ".snodo"
    (snodo / "plans" / "main").mkdir(parents=True)
    (snodo / "plans" / "main" / "status.json").write_text(json.dumps({"tasks": plan_tasks}))
    for task_id, state in states.items():
        _write_task_state(tmp_path, task_id, state)
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    from snodo.infrastructure.session import SessionManager

    mgr = SessionManager()
    sess = mgr.create_session("producer", str(tmp_path))
    (snodo / "state.json").write_text(json.dumps({
        "current_mode": "producer",
        "active_session": {"producer": sess.session_id},
        "metadata": {},
    }))
    return tmp_path






def test_fmt_when_answers_when_not_how_long():
    """A stamp is a clock time within a day, a dated stamp beyond it."""
    now = datetime(2026, 5, 4, 12, 0, tzinfo=UTC).timestamp()
    assert fmt_when(now - 45, now) == "11:59"
    assert fmt_when(now - 3 * 86400, now) == "01 May 12:00"
    assert fmt_when(now - 400 * 86400, now) == "2025-03-30 12:00"
    assert fmt_when(None, now) == "—"






# ---------------------------------------------------------------------------
# 9. Silence warns only where it can mean trouble
# ---------------------------------------------------------------------------


def test_finished_row_last_is_not_a_warning_but_silent_running_is(tmp_path):
    """A finished row's Last reads like any other timestamp; a run that is
    supposed to be alive and has gone quiet is still the one that warns."""
    from snodo.dashboard.liveness import PhaseMarker

    now = time.time()
    provider = DashboardDataProvider(str(tmp_path))

    finished = RunRow(
        kind="task", run_id="t_done", description="", status="completed",
        pid=None, started_at=now - 4 * 86400,
        markers=[PhaseMarker(ts=now - 4 * 86400, source="audit", label="task_complete")],
    )
    running = RunRow(
        kind="task", run_id="t_live", description="", status="running",
        pid=None, started_at=now - 4 * 86400,
        markers=[PhaseMarker(ts=now - 3600, source="audit", label="coder")],
    )

    finished_last = provider.liveness_cells(finished)[3]
    assert finished_last == fmt_when(
        finished.last_moved(), provider.get_liveness_snapshot()["now"]
    )
    assert "red" not in finished_last and "[" not in finished_last

    running_last = provider.liveness_cells(running)[3]
    assert "bold red" in running_last


# ---------------------------------------------------------------------------
# 10. What the spend bought: completed / failed / uncounted
# ---------------------------------------------------------------------------


def test_cost_rollup_splits_outcomes_and_names_the_uncounted(tmp_path):
    """The split reports known spend per outcome, and a run whose cost was
    never recorded is named, never folded in as a zero."""
    from snodo.dashboard.liveness import cost_rollup

    now = time.time()

    def _row(rid, status, cost):
        return RunRow(
            kind="task", run_id=rid, description="", status=status,
            pid=None, started_at=now, cost_total=cost,
        )

    runs = [
        _row("t_done", "completed", 1.0),
        _row("t_failed", "failed", 0.25),
        _row("t_errored", "errored", 0.75),
        _row("t_live", "running", 2.0),
        _row("t_unknown", "failed", None),  # no record — not a zero
    ]
    rollup = cost_rollup(runs, {})

    assert rollup["total"] == pytest.approx(4.0)  # unknown excluded
    assert rollup["completed_cost"] == pytest.approx(1.0)
    assert rollup["failed_cost"] == pytest.approx(1.0)  # 0.25 + 0.75
    assert rollup["completed_runs"] == 1
    assert rollup["failed_runs"] == 2  # the uncounted failure is not one of them
    assert rollup["ratio"] == pytest.approx(1.0)
    assert rollup["runs_with_cost"] == 4
    assert rollup["runs_without_cost"] == 1


# ---------------------------------------------------------------------------
# 11. The Live Log can be taken out without the dashboard writing to the project
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# 12. A stop says who acts, and a later attempt removes it
# ---------------------------------------------------------------------------


def test_attention_labels_escalation_as_needs_you():
    now = time.time()
    events = [
        {"event_type": "disagreement_escalated",
         "timestamp": datetime.fromtimestamp(now - 120, UTC).isoformat(),
         "data": {"task_ref": "task_alpha"}},
    ]
    analysis = liveness.attention_analysis(events, now)
    assert analysis["awaiting"][0]["label"] == "Needs you"
    assert analysis["halt_outcomes"] == {"escalate": 1}


def test_attention_labels_ten_minute_blocker_as_being_sorted_out():
    now = time.time()
    events = [
        {"event_type": "halt",
         "timestamp": datetime.fromtimestamp(now - 600, UTC).isoformat(),
         "data": {"task_ref": "task_alpha", "halt_type": "blocker"}},
    ]
    analysis = liveness.attention_analysis(events, now)
    assert analysis["awaiting"][0]["label"] == "Stopped, being sorted out"
    assert analysis["halt_outcomes"] == {"blocker": 1}


def test_attention_labels_two_hour_blocker_as_not_picked_up():
    now = time.time()
    events = [
        {"event_type": "halt",
         "timestamp": datetime.fromtimestamp(now - 7200, UTC).isoformat(),
         "data": {"task_ref": "task_alpha", "halt_type": "blocker"}},
    ]
    analysis = liveness.attention_analysis(events, now)
    assert analysis["awaiting"][0]["label"] == "Stopped, not picked up"


def test_attention_drops_a_stop_with_a_later_attempt():
    now = time.time()
    events = [
        {"event_type": "halt",
         "timestamp": datetime.fromtimestamp(now - 7200, UTC).isoformat(),
         "data": {"task_ref": "task_alpha", "halt_type": "blocker"}},
        {"event_type": "dispatch",
         "timestamp": datetime.fromtimestamp(now - 60, UTC).isoformat(),
         "data": {"task_ref": "task_alpha"}},
    ]
    analysis = liveness.attention_analysis(events, now)
    assert analysis["awaiting"] == []
    assert analysis["awaiting_count"] == 0
    assert analysis["halt_outcomes"] == {"blocker": 1}
