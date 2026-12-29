"""Cloud liveness — event-driven snapshot of what a session is running.

FILE: snodo/infrastructure/cloud_liveness.py

The ingest path (``cloud_sync.py``) carries HISTORY: append-only events with a
cursor that advances only on a 2xx, so a failed batch re-sends. That guarantee
is right for history and wrong for LIVENESS — "task 2.1 is in_progress" is
true for forty minutes and then false, and replaying a stale status after a
failed push is worse than the gap it covered. So liveness is a separate path
with opposite mechanics (Fixes #291):

- **Change-driven, with a floor.** A push happens when something actually
  changes — a plan/task/job status transition, or an engine transition event
  observed through the audit log. But a quiet run is still a live run: while
  something is running, at least one push per interval is sent even when
  nothing changed, so silence on the far side once again means the machine
  stopped rather than that the session had nothing new to say (Fixes #323).
  It is still not a heartbeat: a repeat carries the same true snapshot, and a
  session with nothing running still sends nothing.
- **At most once per interval per session, and at least once while
  something is running**, so a burst of transitions coalesces into one write
  and a quiet run is still heard from. The interval defaults to 60 seconds
  and is configurable (``cloud.liveness_interval_seconds``). The snapshot is
  built at send time inside the worker, so the coalesced write carries the
  *later* state. A transition that ends a run (a halt, a completion) bypasses
  the throttle: it is the only record that will tell the far side the run
  stopped, and a throttle that ate it would strand a false "running" until
  the next event.
- **A full snapshot, never a delta.** A lost push is harmless; the next one
  supersedes it entirely.
- **The plan's shape, not its history.** Plans still in play carry every wave
  and task, including pending and settled tasks; only fully completed plans
  collapse to counts. Settled job history remains a tally, so the payload
  grows with plan shape, not elapsed time (Fixes #303, #463).
- **Keyed by session**, which is already project-scoped, already persisted,
  and already survives a restart. The project rides along so the far side can
  join on it.
- **A failed push is dropped**: no queue, no retry, and no cursor. Retryable
   failures are superseded by the next transition; terminal refusals are
   recorded in the shared ``CloudSyncState`` and stop later pushes.
- **Status and identity only** — never payloads, prompts, diffs, file
  contents, paths with home directories, or any user identifier. The
  credential in the Authorization header identifies the person; attribution
  is taken from it on the far side.

Opt-in exactly as sync is: with ``cloud.sync_enabled`` off or no
``cloud.api_key``, a run makes no network call on this path either.
"""

import atexit
import json
import logging
import os
import threading
import time
from collections import Counter
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, Iterable, Literal, NotRequired, Optional, TypedDict
from urllib.parse import quote

from snodo.infrastructure.cloud_sync import CloudSyncState, _should_sync, push_pending_events
from snodo.infrastructure.liveness_calls import collect_calls
from snodo.infrastructure.liveness_join import (
    annotate_plans, known_plan_task_ids, plan_waves, project_row, snapshot_body,
    wire_for_lease,
)
from snodo.infrastructure.liveness_refs import plan_task_ref
from snodo.infrastructure.cloud_backoff import (
    MAX_CLOUD_BACKOFF_SECONDS,
    cloud_backoff_seconds,
    is_transient_status,
    retry_after_seconds,
)
from snodo.infrastructure.paths import resolve_home
from snodo.infrastructure.process_identity import process_identity_matches
from snodo.project import scope_for_project_id

_logger = logging.getLogger(__name__)

# Stay below the cloud's 200-row ingestion ceiling; preserve headroom for
# future wire additions and decide truncation before serialization.
LIVENESS_LIST_LIMIT = 150
_ACTIVE_LIVENESS_STATUSES = {"running", "in_progress", "blocked", "pending"}


def _prioritize_liveness_rows(rows: list, *, status_key: str = "status") -> list:
    """Active rows first, then newest-first within each status group."""
    ordered = sorted(rows, key=lambda row: str(row.get("id", "")))
    ordered.sort(
        key=lambda row: str(row.get("started_at") or row.get("created_at") or ""),
        reverse=True,
    )
    ordered.sort(
        key=lambda row: row.get(status_key) in _ACTIVE_LIVENESS_STATUSES,
        reverse=True,
    )
    return ordered[:LIVENESS_LIST_LIMIT]


LivenessStatus = Literal[
    "pending", "in_progress", "running", "completed", "failed",
    "cancelled", "unmerged", "blocked", "errored", "unknown",
]


class LivenessJob(TypedDict):
    """The identity and state of one live or counted job."""

    id: str
    status: LivenessStatus
    started_at: NotRequired[str | None]


class LivenessRecon(TypedDict):
    """The local identity and progress facts for one running recon."""

    id: str
    query: str
    agent_count: int
    started_at: str | None


class LivenessTask(TypedDict):
    """A plan task, optionally carrying its live jobs."""

    id: str
    status: LivenessStatus
    wave_id: NotRequired[str]
    started_at: NotRequired[str | None]
    completed_at: NotRequired[str | None]
    jobs: NotRequired[list[LivenessJob]]


class LivenessWave(TypedDict):
    """One wave in a plan's declared shape."""

    id: int | str | None
    total: int
    status_counts: dict[LivenessStatus, int]
    wave_ids: NotRequired[list[str]]
    tasks: NotRequired[list[LivenessTask]]


class LivenessPlan(TypedDict):
    """A plan and its completed summary or full task structure."""

    name: str
    total: int
    status_counts: dict[LivenessStatus, int]
    job_status_counts: NotRequired[dict[LivenessStatus, int]]
    waves: NotRequired[list[LivenessWave]]
    tasks: NotRequired[list[LivenessTask]]


class LivenessPlanV6(LivenessPlan, total=False):
    """V6 plan shape, optionally identifying the queue running the plan."""

    queue: str


class LivenessAuditEvent(TypedDict):
    """The last audit event included in a snapshot."""

    event_type: str
    timestamp: str


class LivenessSnapshot(TypedDict):
    """The complete wire payload for one session's liveness state."""

    session_id: str
    project_id: str
    scope: Literal["", "local", "remote"]
    display_name: str
    run_started_at: str | None
    plans: list[LivenessPlan]
    tasks: list[LivenessTask]
    jobs: list[LivenessJob]
    task_status_counts: dict[LivenessStatus, int]
    job_status_counts: dict[LivenessStatus, int]
    last_event: LivenessAuditEvent | None
    last_activity_at: str | None
    snapshot_at: str


class LivenessSnapshotV6(LivenessSnapshot, total=False):
    """V6 snapshot adds optional running recon and plan queue details."""

    plans: list[LivenessPlanV6]
    recons: list[LivenessRecon]


class LocalLivenessSnapshot(LivenessSnapshot, total=False):
    """Snapshot facts available locally but not part of the v5 wire schema."""

    recons: list[LivenessRecon]


#: Default per-session push interval. It is a ceiling and a floor: at most one
#: push per interval (a burst of transitions coalesces into one write) and, at
#: least one while something is running, so a quiet run is still heard from
#: (Fixes #323). A deployment may lower it with
#: ``cloud.liveness_interval_seconds``; the default stays 60 seconds.
LIVENESS_THROTTLE_SECONDS = 60.0

#: Bounded tail read for "what the last event was and when".
_TAIL_BYTES = 64 * 1024

#: Engine transitions worth a liveness push. Anything not in this list is
#: either restatement (``session_decision_updated`` ships ~75% of all events)
#: or chain noise for the live view. The types are existing audit vocabulary;
#: only *when* they travel is changing (Fixes #291).
TRIGGER_EVENTS = frozenset({
    "dispatch",
    "transition",
    "halt",
    "task_complete",
    "task_merged",
    "token_consumed",
    "post_validation_route",
    "verification_executed",
    "unverified_merge_blocked",
    "execution_failed",
    "session_started",
    "session_task_changed",
    "recon_started",
    "recon_completed",
})

#: Transitions that end a run's claim to be live. These bypass the throttle:
#: dropping the sole record of "this stopped" would strand a false "running"
#: until some later event happened to displace it.
TERMINAL_EVENTS = frozenset({
    "halt",
    "task_complete",
    "task_merged",
    "execution_failed",
    "unverified_merge_blocked",
})

#: Events that bypass the interval throttle. Recon start and end join the
#: terminal engine transitions: a recon is often shorter than the push
#: interval, so neither its start nor its completion may be lost to it.
_THROTTLE_BYPASS_EVENTS = TERMINAL_EVENTS | frozenset({
    "recon_started",
    "recon_completed",
})

#: Plan-task statuses that settle a task (the planner's own vocabulary). The
#: planner forces a push for these, and only these, so a burst of ordinary
#: writes still coalesces.
TERMINAL_PLAN_STATUSES = frozenset({
    "completed", "blocked", "errored", "unmerged",
})

#: Statuses that mean a plan task has not begun. Used only to decide whether
#: the session has *anything* worth publishing — never to rename a status on
#: the wire.
_PENDING_TASK_STATUS = "pending"

#: Statuses that mean a task or job record has settled. The same vocabulary
#: the CLI and the dashboard already treat as terminal (``task_cmd``'s
#: ``_TASK_TERMINAL_STATUSES``); nothing new. Used only to decide what is
#: detail (a live record, enumerated) and what is a settled branch (counted)
#: — never to rename a status on the wire (Fixes #303).
_SETTLED_RUN_STATUSES = frozenset({
    "completed", "failed", "cancelled", "unmerged", "blocked",
})

# Keep this in step with the CLI liveness view. A non-terminal state record is
# not evidence of a live process by itself.
_STALE_AFTER_SECONDS = 600.0

# Per-session push bookkeeping: session_id -> {"last_push": float|None,
# "in_flight": bool, "timer": threading.Timer|None}. Guards the throttle
# check, the in-flight flag and the floor timer, not the network write.
_lock = threading.Lock()
_sessions: dict = {}
_warned_sessions: set[str] = set()

#: Cache for the sync gate: it answers the same config question on every audit
#: transition, and a config load per event would put file IO on the run's
#: critical path. Re-read after _GATE_TTL_SECONDS or any explicit recheck.
#: The loaded config is held beside the answer so the push interval can be
#: read from it without a second load (Fixes #323).
_GATE_TTL_SECONDS = 5.0
_gate_cache: dict = {"value": None, "config": None, "checked_at": 0.0}


def _gate_config() -> Optional[dict]:
    """The configuration behind the gate, loaded at most once per TTL."""
    now = time.monotonic()
    with _lock:
        cached = _gate_cache["config"]
        fresh = (
            cached is not None
            and now - _gate_cache["checked_at"] < _GATE_TTL_SECONDS
        )
        if fresh:
            return cached
    from snodo.config import ConfigManager
    config = ConfigManager().load()
    with _lock:
        _gate_cache["config"] = config
        _gate_cache["value"] = _should_sync(config)
        _gate_cache["checked_at"] = now
    return config


def _sync_gate_open(config: Optional[dict] = None) -> bool:
    """``_should_sync`` behind a short-lived cache (Fixes #291)."""
    import os
    if os.environ.get("SNODO_BENCHMARK") == "1":
        return False
    if config is not None:
        return _should_sync(config)
    now = time.monotonic()
    with _lock:
        fresh = (
            _gate_cache["value"] is not None
            and now - _gate_cache["checked_at"] < _GATE_TTL_SECONDS
        )
        if fresh:
            return bool(_gate_cache["value"])
    return _should_sync(_gate_config())


def _interval_seconds(config: Optional[dict] = None, session_id: Optional[str] = None) -> float:
    """The push interval: ``cloud.liveness_interval_seconds`` or the default.

    One knob drives both the ceiling and the floor. A non-positive or
    unreadable value falls back to :data:`LIVENESS_THROTTLE_SECONDS` rather
    than disabling the throttle (Fixes #323).
    """
    if session_id:
        from snodo.infrastructure.cloud_lease import get_current_lease
        lease = get_current_lease(session_id)
        if lease is not None and lease.cadence_s is not None and lease.cadence_s > 0:
            return lease.cadence_s
    if config is None:
        config = _gate_config()
    raw = None
    if isinstance(config, dict):
        cloud = config.get("cloud")
        if isinstance(cloud, dict):
            raw = cloud.get("liveness_interval_seconds")
    try:
        interval = float(raw)
    except (TypeError, ValueError):
        interval = 0.0
    return interval if interval > 0 else LIVENESS_THROTTLE_SECONDS


def reset_liveness_state() -> None:
    """Forget all per-session throttle state. Test seam; production never calls it."""
    global _ARMED, _ARM_COUNT
    with _INSTALL_LOCK:
        _ARM_COUNT = 0
        _ARMED = False
    with _lock:
        for st in _sessions.values():
            timer = st.get("timer")
            if timer is not None:
                timer.cancel()
        _sessions.clear()
        _threads.clear()
        _warned_sessions.clear()
        _gate_cache["value"] = None
        _gate_cache["config"] = None
        _gate_cache["checked_at"] = 0.0
    with _audit_cache_lock:
        _audit_cache.clear()
        _queue_cache.clear()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def request_liveness_push(
    session_id: str,
    project_root: str,
    force: bool = False,
    config: Optional[dict] = None,
    include_mock: bool = False,
) -> bool:
    """Coalesce-check, then fire the snapshot push off-thread.

    Returns True when a push was started. A push in flight absorbs later
    transitions (the worker builds its snapshot at send time, so the wire
    write carries the newest state); a request inside the throttle window is
    dropped, because a push already represents current truth and a stale
    snapshot is worth less than nothing. The floor timer calls this same
    function between transitions, so a running session is heard from even
    when nothing changed (Fixes #323). ``force`` — reserved for terminal
    transitions — bypasses the window, never the in-flight merge.
    """
    if not session_id or not _sync_gate_open(config):
        return False
    if _delivery_skip_reason(project_root, session_id, include_mock=include_mock):
        return False
    if CloudSyncState().is_refused(session_id):
        return False
    now = time.monotonic()
    interval = _interval_seconds(config, session_id)
    with _lock:
        st = _sessions.setdefault(
            session_id, {"last_push": None, "in_flight": False, "timer": None,
                          "failures": 0, "blocked_until": 0.0},
        )
        if st["in_flight"]:
            return False
        if now < st.get("blocked_until", 0.0):
            return False
        if not force and st["last_push"] is not None \
                and now - st["last_push"] < interval:
            return False
        st["in_flight"] = True
    from threading import Thread
    thread = Thread(target=_deliver, args=(session_id, project_root, include_mock), daemon=True)
    with _lock:
        _threads.append(thread)
    thread.start()
    return True


#: Live push threads, drained once at process exit by :func:`wait_for_pushes`
#: with the same bounded-wait discipline the ingest flush uses: a slow cloud
#: must never hang the process, and an abandoned push is simply dropped.
_threads: list = []
_FLUSH_BUDGET = 3.0


def wait_for_pushes(timeout: float = _FLUSH_BUDGET) -> None:
    """Join in-flight liveness pushes, bounded, once, at exit (Fixes #291).

    The last push of a run — the one carrying its terminal state — starts in
    a daemon thread inside ``_execute_task``'s teardown; without this the
    process would exit before the snapshot reached the wire. Each thread gets
    at most the remaining budget; a thread still running when the budget is
    spent is abandoned (the push is dropped — that is the contract).
    """
    deadline = time.monotonic() + timeout
    while True:
        with _lock:
            if not _threads:
                return
            thread = _threads.pop(0)
        remaining = deadline - time.monotonic()
        if remaining > 0 and thread.is_alive():
            thread.join(timeout=remaining)


# Registered at import so every process that can start a push drains it at
# exit, bounded. A no-op when no push is pending. Daemon threads are only
# killed after all atexit handlers have run, so the ordering relative to the
# ingest flush (cloud_sync) costs wall-clock, not delivery.
atexit.register(wait_for_pushes)


def _deliver(session_id: str, project_root: str, include_mock: bool = False) -> None:
    """Build the snapshot at send time and push it once. Never raises, never retries.

    A push that leaves something running arms the floor timer for the next
    interval, so the session is heard from even if no transition follows; a
    push whose work has all settled (or that finds nothing at all) arms
    nothing, and the silence after it is true (Fixes #323).
    """
    live = False
    try:
        snapshot = build_liveness_snapshot(session_id, project_root)
        if snapshot is None:
            # Nothing has run in this session: no status is true yet, and a
            # payload of "everything pending" would be noise (Fixes #291).
            return
        if not any(snapshot.get(key) for key in ("plans", "tasks", "jobs", "recons")):
            return
        with _lock:
            _sessions.setdefault(
                session_id, {"last_push": None, "in_flight": False, "timer": None,
                              "failures": 0, "blocked_until": 0.0},
            )["last_push"] = time.monotonic()
        live = _snapshot_is_live(snapshot)
        success, server_delay, transient = _post_snapshot(snapshot, project_root=project_root, include_mock=include_mock)
        with _lock:
            st = _sessions[session_id]
            if success or not transient:
                st["failures"] = 0
                st["blocked_until"] = 0.0
            else:
                st["failures"] += 1
                delay = cloud_backoff_seconds(
                    st["failures"], server_delay,
                    cap=MAX_CLOUD_BACKOFF_SECONDS,
                )
                st["blocked_until"] = time.monotonic() + delay
                live_delay = delay
    except Exception as exc:  # noqa: BLE001 — a liveness push never disturbs the run
        _report_push(session_id, f"liveness snapshot -> no response: {exc}")
    finally:
        with _lock:
            st = _sessions.get(session_id)
            if st is not None:
                st["in_flight"] = False
            me = threading.current_thread()
            if me in _threads:
                _threads.remove(me)
        # Arm the floor only after this delivery is no longer in flight: a
        # beat that fires mid-delivery sees the in-flight flag and stands
        # down, so the next one has to be armed here or the floor would die
        # behind a slow push (Fixes #323).
        if live:
            try:
                _schedule_floor(session_id, project_root, locals().get("live_delay"))
            except Exception as exc:  # noqa: BLE001 — a push never disturbs the run
                _logger.debug("Liveness floor not armed for %s: %s", session_id, exc)
        # Every delivery, including a settled or empty one, flushes pending
        # audit events through the ingest path under its own gates and cursor.
        # Started off-thread and guarded so it never delays or fails the push,
        # the floor re-arm, or the caller.
        try:
            push_pending_events(project_root)
        except Exception as exc:  # noqa: BLE001 — never disturb the run
            _logger.debug("Pending event push skipped for %s: %s", project_root, exc)


def _schedule_floor(
    session_id: str, project_root: str, delay: Optional[float] = None,
) -> None:
    """Arm the next floor push for *session_id*, replacing any pending one.

    Called by a delivery that leaves work running. The timer is daemon and
    single per session: replacing is cheaper to reason about than tracking
    generations, and the throttle still caps the wire at one push per
    interval even if two ever overlap.
    """
    interval = _interval_seconds(session_id=session_id)
    delay = interval if delay is None else max(interval, delay)
    token = object()
    timer = threading.Timer(
        delay, _floor_tick, args=(session_id, project_root, token),
    )
    timer.daemon = True
    with _lock:
        st = _sessions.get(session_id)
        if st is None:
            return
        old = st.get("timer")
        if old is not None:
            old.cancel()
        st["timer"] = timer
        st["timer_token"] = token
    timer.start()


def _floor_tick(session_id: str, project_root: str, token: object) -> None:
    """One floor beat: push again if the session is still running.

    A stale beat — one whose timer was replaced by a newer delivery — stands
    down, so it cannot clear the newer timer's bookkeeping. A beat that finds
    a delivery in flight stands down too: that delivery's own completion arms
    the next beat. A request inside the window is dropped by the throttle,
    and the push that closed the window armed the next beat, so the floor is
    never left unarmed by a drop.
    """
    with _lock:
        st = _sessions.get(session_id)
        if st is None or st.get("timer_token") is not token:
            return
        st["timer"] = None
        st["timer_token"] = None
        if st["in_flight"]:
            return
    request_liveness_push(session_id, project_root)


def _snapshot_is_live(snapshot: LivenessSnapshot) -> bool:
    """True when the snapshot still has work running.

    This is the floor's gate, and it is deliberately narrower than the
    send gate: a session whose every task and job has settled is finished,
    not running, and its terminal push is the last word — the floor must not
    keep repeating a settled snapshot and turn a finished run into a
    heartbeat (Fixes #323).

    The collapsed snapshot is enough to decide. Enumerated top-level tasks,
    jobs and running recons are live by construction; a plan counts as live
    while any of its statuses is neither terminal nor ``pending``, and a job
    nested under a settled node keeps its task live so a straggler cannot
    hide.
    """
    if snapshot.get("tasks") or snapshot.get("jobs") or snapshot.get("recons"):
        return True
    for plan in snapshot.get("plans") or []:
        counts = [plan.get("status_counts") or {}]
        for wave in plan.get("waves") or []:
            counts.append(wave.get("status_counts") or {})
            for task in wave.get("tasks") or []:
                if task.get("jobs"):
                    return True
        for task in plan.get("tasks") or []:
            if task.get("jobs"):
                return True
        for bucket in counts:
            if any(
                count and status not in TERMINAL_PLAN_STATUSES
                and status != _PENDING_TASK_STATUS
                for status, count in bucket.items()
            ):
                return True
    return False


def _post_snapshot(
    snapshot: LocalLivenessSnapshot, config: Optional[dict] = None,
    project_root: Optional[str] = None, include_mock: bool = False,
) -> tuple[bool, float | None, bool]:
    """POST the snapshot to ``{liveness_url}/i/{jti}``. Drop on failure.

    Deliberately unlike the ingest path: no retry loop and no cursor. A
    retryable failed liveness push is superseded by the next transition's
    snapshot, which carries the *current* truth (Fixes #291). A terminal
    refusal is recorded in the same persisted state as audit sync, so both
    senders stop until an explicit operator retry succeeds.
    """
    import httpx

    from snodo.config import ConfigManager, get_cloud_liveness_url

    if config is None:
        config = ConfigManager().load()
    from snodo.infrastructure.cloud_credentials import safe_cloud_sync_credential

    api_key, oauth = safe_cloud_sync_credential(config)
    if not api_key:
        return False, None, False
    state = CloudSyncState()
    session_id = snapshot["session_id"]
    if state.is_refused(session_id):
        return False, None, False

    from snodo.config import get_cloud_lease_url
    from snodo.infrastructure.cloud_lease import (
        get_admission_lease, get_last_admission_error, invalidate_lease,
    )

    lease_url = get_cloud_lease_url(config)
    liveness_url = get_cloud_liveness_url(config)
    for lease_attempt in range(2):
        lease = get_admission_lease(
            api_key, lease_url, session_id=session_id, sync_state=state,
            oauth=oauth, config=config,
        )
        if lease is None:
            _report_push(session_id, get_last_admission_error() or
                         f"{lease_url.rstrip('/')}/m -> no response: lease unavailable", state)
            return False, None, not state.is_refused(session_id)
        # Recons are local until the lease advertises v6; join keys wait for
        # v12. Missing capability metadata preserves the exact v5 body. A
        # recon-only snapshot has nothing to say under an older lease: skip it
        # as a normal outcome, recording no push error.
        interface_version = getattr(lease, "interface_version", None)
        if (
            snapshot.get("recons")
            and not (
                snapshot.get("plans")
                or snapshot.get("tasks")
                or snapshot.get("jobs")
            )
            and (interface_version or 0) < 6
        ):
            return False, None, False
        wire_snapshot = wire_for_lease(snapshot, interface_version)
        if (project_root and (getattr(lease, "interface_version", None) or 0) >= 9
                and _sync_gate_open(config)):
            from snodo.infrastructure.cloud_live_specs import prepare_snapshot
            from snodo.infrastructure.cloud_live_specs import delivery_suppressed
            if not delivery_suppressed(project_root, session_id, include_mock=include_mock):
                wire_snapshot = prepare_snapshot(wire_snapshot, project_root, liveness_url, api_key)
        body = json.dumps(wire_snapshot).encode()
        url = f"{liveness_url.rstrip('/')}/i/{quote(lease.jti, safe='')}"
        try:
            response = httpx.post(
                url,
                content=body,
                headers={
                    "Authorization": f"Bearer {lease.token}",
                    "Content-Type": "application/json",
                },
                timeout=10.0,
            )
        except Exception as exc:  # noqa: BLE001 — dropped; the next transition re-pushes
            _report_push(session_id, f"{url} -> no response: {exc}", state)
            return False, None, True

        if 200 <= response.status_code < 300:
            state.record_liveness_push(session_id)
            return True, None, False

        reason = f"{url} -> HTTP {response.status_code}: {response.text[:500].strip() or 'No server message'}"
        if response.status_code == 401 and lease_attempt == 0:
            invalidate_lease(lease)
            continue
        _report_push(session_id, reason, state)
        terminal = 400 <= response.status_code < 500 and response.status_code not in (404, 429)

        if terminal:
            state.record_refusal(
                session_id, reason=reason, status_code=response.status_code,
            )
            return False, None, False

        transient = is_transient_status(response.status_code)
        server_delay = retry_after_seconds(getattr(response, "headers", None)) if transient else None
        return False, server_delay, transient
    return False, None, False


def _report_push(session_id: str, reason: str, state: Optional[CloudSyncState] = None) -> None:
    """Keep every failure visible in status, but warn only once per run/session."""
    (state or CloudSyncState()).record_liveness_push(session_id, error=reason)
    with _lock:
        first = session_id not in _warned_sessions
        _warned_sessions.add(session_id)
    if first:
        _logger.warning("Liveness push failed (dropped): %s", reason)


# ---------------------------------------------------------------------------
# Snapshot construction — status and identity, nothing else
# ---------------------------------------------------------------------------


def build_liveness_snapshot(
    session_id: str, project_root: str,
) -> Optional[LocalLivenessSnapshot]:
    """Assemble the full current state for *session_id*, or None when the
    session has nothing running (Fixes #291).

    The payload carries the plan's *shape* — plan, then waves, then tasks,
    then the jobs beneath them — the way `snodo plan status` renders it
    (Fixes #303, #463). Every task of a plan still in play is visible;
    a fully completed plan is a count and a summary. What is sent grows
    with the plan's shape, never with elapsed time: settled job history
    is tallied, not re-shipped.

    Read-only over the same records the plan-status view reads — plan files,
    task and job ``state.json`` — plus the session file and the audit tail
    for "what the last event was and when". ``last_event`` is exactly that:
    the last decision recorded in the governance log, nothing more. When a
    status write moved without appending an audit event, the file's mtime
    still says so, and ``last_activity_at`` carries the newest of those
    marks: when something last happened, across everything this snapshot
    reports (Fixes #324). A torn or corrupt read is skipped,
    never fatal: a snapshot missing one job still carries the truth about the
    rest.
    """
    root = Path(project_root)
    session = _read_json(resolve_home() / "sessions" / f"{session_id}.json")
    task_rows = _collect_runs(root / ".snodo" / "tasks")
    job_rows = _collect_runs(root / ".snodo" / "jobs", job_dirs=True)
    recons = _collect_recons(root / ".snodo" / "recons", time.time())
    plans, tallied_refs, detailed_refs, tallied_job_ids, nested_job_ids = \
        _collect_plans(root, task_rows, job_rows)
    queue_by_plan = _queue_by_running_plan(root / ".snodo" / "audit.log")
    for plan in plans:
        queue = queue_by_plan.get(plan["name"])
        if queue:
            plan["queue"] = queue
    last_event = _last_audit_event(root / ".snodo" / "audit.log")
    last_activity_at = _last_activity_at(root, last_event)

    live_task_rows = [
        row for row in task_rows
        if not _run_is_stale(row, time.time())
    ]
    live_job_rows = [
        row for row in job_rows
        if not _run_is_stale(row, time.time())
    ]
    has_existing_liveness = _anything_running(plans, live_task_rows, live_job_rows)
    if not has_existing_liveness and not recons:
        return None

    project_id = ""
    run_started_at = None
    if isinstance(session, dict):
        project_id = str(session.get("project_id") or "")
        run_started_at = session.get("created_at")
    if run_started_at is None:
        starts = [r["started_at"] for r in task_rows + job_rows if r.get("started_at")]
        run_started_at = min(starts) if starts else None
    run_started_at = _as_iso(run_started_at)

    # Records the plan structure already carries are not enumerated a second
    # time once settled; a record that is still live always stays enumerated —
    # at the plan frontier if the structure shows it there, at the top level
    # otherwise — so nothing running can be hidden by the collapsing
    # (Fixes #303).
    live_tasks, task_counts = _unreported(task_rows, tallied_refs, detailed_refs)
    live_jobs, job_counts = _unreported(job_rows, tallied_job_ids, nested_job_ids)
    # Status counts deliberately cover the complete local inventory, including
    # rows represented by counts instead of detail; the bounded arrays carry
    # only prioritized row detail.
    live_tasks = _prioritize_liveness_rows(live_tasks)
    live_jobs = _prioritize_liveness_rows(live_jobs)
    plans = annotate_plans(_prioritize_plan_nodes(plans))
    snapshot: LocalLivenessSnapshot = snapshot_body(
        session_id=session_id, project_id=project_id,
        scope=scope_for_project_id(project_id) if project_id else "",
        display_name=Path(project_root).name if project_root else "",
        run_started_at=run_started_at, plans=plans, tasks=live_tasks,
        jobs=live_jobs, recons=recons,
        calls=collect_calls(root, live_job_rows),
        task_status_counts=task_counts, job_status_counts=job_counts,
        last_event=last_event, last_activity_at=last_activity_at,
        snapshot_at=_now_iso(),
    )
    return snapshot


#: Per-process incremental cache for plan-run queue attribution, keyed by
#: audit log path: ``(identity, offset, queues)``. Each call reads only the
#: bytes appended since the previous one; a changed file identity (rotation)
#: or a size below the offset (truncation) restarts from the first line.
#: Shares ``_audit_cache_lock`` with the delivery-log cache.
_queue_cache: dict[Path, tuple] = {}


def _queue_by_running_plan(audit_path: Path) -> dict[str, str]:
    """Return queue attribution from each plan's latest start record.

    Scans only bytes appended since the previous call and skips lines that
    cannot be a plan_run without decoding them. Rotation or truncation
    restarts from the start; the mapping equals a full read of the log.
    """
    with _audit_cache_lock:
        try:
            with audit_path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                entry = _queue_cache.get(audit_path)
                offset, queues = (entry[1], dict(entry[2])) if entry and entry[0] == identity and stat.st_size >= entry[1] else (0, {})
                stream.seek(offset)
                data = stream.read()
        except OSError:
            _queue_cache.pop(audit_path, None)
            return {}
        for raw in data.splitlines(keepends=True):
            offset += len(raw)
            if b"plan_run" in raw:
                try:
                    event = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if isinstance(event, dict) and event.get("event_type") == "plan_run":
                    info = event.get("data") or {}
                    plan = info.get("plan_name") or info.get("name")
                    if plan and info.get("trigger") == "queue" and info.get("queue"):
                        queues[str(plan)] = str(info["queue"])
                    elif plan:
                        queues.pop(str(plan), None)
        _queue_cache[audit_path] = (identity, offset, queues)
        return dict(queues)


def _collect_recons(recons_dir: Path, now: float) -> list[LivenessRecon]:
    """Read running recons locally; terminal and stale records are omitted.

    A recon stores the owning process pid when it starts, so a dead process is
    dropped immediately. Older records without a pid use the same inactivity
    window as stale jobs, preventing abandoned state from staying live forever.
    """
    if not recons_dir.is_dir():
        return []
    recons = []
    for entry in sorted(recons_dir.iterdir()):
        if not entry.is_dir():
            continue
        state = _read_json(entry / "state.json")
        if state is None or state.get("status") != "running":
            continue
        pid = state.get("pid") if isinstance(state.get("pid"), int) else None
        if pid is not None and _pid_alive(pid) is False:
            continue
        activity = _mtime_or_none(entry / "state.json")
        if pid is None and (activity is None or now - activity >= _STALE_AFTER_SECONDS):
            continue
        agents = state.get("agents")
        recons.append({
            "id": str(state.get("recon_id") or entry.name),
            "query": str(state.get("query") or "")[:200],
            "agent_count": len(agents) if isinstance(agents, list) else 0,
            "started_at": _as_iso(state.get("created_at")),
        })
    return recons


def _read_json(path: Path) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        _logger.debug("liveness: %s unreadable: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def root_obj(root: Path) -> Path:
    """The snodo home the session files live under (indirection for tests)."""
    return resolve_home()


def _as_iso(value: Any) -> Any:
    """Epoch numbers become ISO strings; anything else passes through."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC).isoformat()
    return value


def _task_entry_status(entry: Any) -> str:
    """The planner's status string for one status.json entry, verbatim."""
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return str(entry.get("status", "unknown"))
    return "unknown"


def _status_counts(statuses: Iterable[str]) -> dict:
    """Per-status tally of existing status values, in a stable order."""
    return dict(sorted(Counter(statuses).items()))


def _collect_plans(
    root: Path,
    task_rows: list,
    job_rows: list,
) -> tuple[list[LivenessPlan], set[str], set[str], set[str], set[str]]:
    """One entry per plan that has begun, carrying the plan's shape.

    Returns ``(plan_nodes, tallied_refs, detailed_refs, tallied_job_ids,
    nested_job_ids)``: the task refs whose statuses the structure tallies,
    the refs it shows in detail, the settled jobs counted inside a plan node,
    and the live jobs nested under a task — everything the caller must not
    enumerate a second time at the top level.

    A plan whose status file has no entries yet, or only ``pending`` tasks,
    has not started and is left out: this payload answers "what is running",
    and the planner's ``pending`` default is not an answer. Inside a begun
    plan, every wave and task is sent, including settled and pending members.
    Only a fully completed plan collapses to counts (Fixes #303, #463).
    """
    plans_dir = root / ".snodo" / "plans"
    if not plans_dir.is_dir():
        return [], set(), set(), set(), set()

    tasks_by_id = {r["id"]: r for r in task_rows}
    infos: list = []
    for plan_path in sorted(plans_dir.iterdir()):
        if not plan_path.is_dir():
            continue
        status = _read_json(plan_path / "status.json")
        if not status:
            continue
        entries = status.get("tasks") or {}
        statuses = {
            task_id: _task_entry_status(entry)
            for task_id, entry in entries.items()
        }
        waves = plan_waves(plan_path)
        if waves:
            # plan.yml tasks with no status entry have not begun; counting
            # them as pending keeps "total" honest without inventing a status.
            for wave in waves:
                if isinstance(wave, dict):
                    for task_id in wave.get("tasks") or []:
                        statuses.setdefault(str(task_id), _PENDING_TASK_STATUS)
        if not any(s != _PENDING_TASK_STATUS for s in statuses.values()):
            continue
        infos.append({
            "name": plan_path.name, "statuses": statuses,
            "entries": entries, "waves": waves,
        })

    # Attribute each job to the first plan (sorted by name) declaring its
    # task. A settled job joins that plan's tally; a live job waits to be
    # nested under its task node, and surfaces at the top level if it never
    # gets one — a live record is never hidden by the collapsing.
    ref_owner: dict = {}
    for idx, info in enumerate(infos):
        for task_id in info["statuses"]:
            ref_owner.setdefault(task_id, idx)
    settled_job_ids: set = set()
    settled_job_counts: list = [Counter() for _ in infos]
    live_jobs_by_ref: list = [{} for _ in infos]
    for job in job_rows:
        idx = ref_owner.get(job.get("task_ref") or "")
        if idx is None:
            continue
        if job["status"] in _SETTLED_RUN_STATUSES:
            settled_job_ids.add(job["id"])
            settled_job_counts[idx][job["status"]] += 1
        else:
            live_jobs_by_ref[idx].setdefault(job["task_ref"], []).append(job)

    nodes: list = []
    nested_job_ids: set = set()
    detailed_refs: set = set()
    for idx, info in enumerate(infos):
        statuses = info["statuses"]
        node = {
            "name": info["name"],
            "total": len(statuses),
            "status_counts": _status_counts(statuses.values()),
        }
        if settled_job_counts[idx]:
            node["job_status_counts"] = dict(sorted(settled_job_counts[idx].items()))
        if all(s == "completed" for s in statuses.values()):
            # The whole plan is a completed branch: counts and summary, no
            # member list. Its live stragglers stay at the top level.
            nodes.append(node)
            continue
        live_for_ref = live_jobs_by_ref[idx]

        def task_node(task_id: str) -> dict:
            if statuses[task_id] not in TERMINAL_PLAN_STATUSES:
                # The node itself represents a live task, so it claims the
                # engine's live record for that ref. A settled node claims
                # nothing live: a record still running under a task the
                # planner calls finished must surface, not vanish.
                detailed_refs.add(task_id)
            tnode = {"id": task_id, "task_ref": task_id, "status": statuses[task_id]}
            registry_wave_id = tasks_by_id.get(task_id, {}).get("wave_id")
            if registry_wave_id:
                tnode["wave_id"] = registry_wave_id
            live = live_for_ref.get(task_id, [])
            started = tasks_by_id.get(task_id, {}).get("started_at")
            if not started:
                starts = [j["started_at"] for j in live if j.get("started_at")]
                started = min(starts) if starts else None
            if started:
                tnode["started_at"] = started
            entry = info["entries"].get(task_id)
            completed = entry.get("completed_at") if isinstance(entry, dict) else None
            if not completed:
                completed = tasks_by_id.get(task_id, {}).get("completed_at")
            if completed:
                tnode["completed_at"] = _as_iso(completed)
            if live:
                tnode["jobs"] = _prioritize_liveness_rows([
                    project_row(j, task_ref=task_id, extras=False) for j in live
                ])
                nested_job_ids.update(j["id"] for j in live)
            return tnode

        enumerated: set = set()
        if info["waves"] is not None:
            wave_nodes = []
            for wave in info["waves"]:
                if not isinstance(wave, dict):
                    continue
                members = []
                for task_id in wave.get("tasks") or []:
                    task_id = str(task_id)
                    if task_id in statuses and task_id not in enumerated:
                        enumerated.add(task_id)
                        members.append(task_id)
                wave_node = {
                    "id": wave.get("id"),
                    "total": len(members),
                    "status_counts": _status_counts(statuses[t] for t in members),
                }
                registry_wave_ids = sorted({
                    tasks_by_id[t]["wave_id"]
                    for t in members
                    if tasks_by_id.get(t, {}).get("wave_id")
                })
                if registry_wave_ids:
                    wave_node["wave_ids"] = registry_wave_ids
                wave_node["tasks"] = _prioritize_liveness_rows(
                    [task_node(t) for t in members]
                )
                wave_node["tasks"] = wave_node["tasks"][:LIVENESS_LIST_LIMIT]
                wave_nodes.append(wave_node)
            node["waves"] = wave_nodes
        leftover = [
            t for t in statuses if t not in enumerated
        ]
        if leftover:
            node["tasks"] = _prioritize_liveness_rows(
                [task_node(t) for t in leftover]
            )
        nodes.append(node)

    # A settled record whose task ref is tallied by a plan node is not
    # enumerated a second time at the top level; a live record is claimed
    # only where the structure actually shows it (a task node, a nested
    # job). Anything still running that the plan collapsed away surfaces
    # top-level — the collapsing may reorder the picture, never hide it.
    started_refs = {
        task_id
        for info in infos
        for task_id, s in info["statuses"].items()
        if s != _PENDING_TASK_STATUS
    }
    return _prioritize_plan_nodes(nodes), started_refs, detailed_refs, settled_job_ids, nested_job_ids


def _prioritize_plan_nodes(plans: list) -> list:
    """Cap plans, retaining in-play plans before completed summaries."""
    return sorted(
        plans,
        key=lambda plan: (
            any(status in _ACTIVE_LIVENESS_STATUSES
                for status, count in plan.get("status_counts", {}).items() if count),
            str(plan.get("name", "")),
        ),
        reverse=True,
    )[:LIVENESS_LIST_LIMIT]


def _unreported(
    rows: list, settled_claimed: set, live_claimed: set,
) -> tuple[list[LivenessTask | LivenessJob], dict[LivenessStatus, int]]:
    """Split top-level records into live detail and a settled tally.

    A settled record already tallied by the plan structure (*settled_claimed*)
    is left out; one still running (*rows*) is enumerated in full unless the
    structure already shows it (*live_claimed*). Nothing running may be
    reduced to a number, and nothing counted may be enumerated twice
    (Fixes #303).
    """
    live: list = []
    counts: Counter = Counter()
    for row in rows:
        if row["status"] in _SETTLED_RUN_STATUSES:
            if row["id"] not in settled_claimed:
                counts[row["status"]] += 1
            continue
        if _run_is_stale(row, time.time()):
            continue
        if row["id"] in live_claimed:
            continue
        live.append(project_row(row))
    return live, dict(sorted(counts.items()))


def _collect_runs(
    runs_dir: Path, job_dirs: bool = False,
) -> list[LivenessTask | LivenessJob]:
    """Task or job records: id, status, started_at — nothing more.

    ``description`` (the spec), ``halt`` payloads and ``usage`` stay on the
    disk: the emit contract refuses payloads and prompts on the wire, and
    these fields carry them. A job directory also carries the identity of
    the task it ran (``task.json``), read here as an internal link for the
    snapshot's structure — only the task id travels, never the spec.
    """
    if not runs_dir.is_dir():
        return []
    known = known_plan_task_ids(runs_dir.parent / "plans")
    rows: list = []
    for entry in sorted(runs_dir.iterdir()):
        if not entry.is_dir():
            continue
        if job_dirs and not entry.name.startswith("j_"):
            continue
        state = _read_json(entry / "state.json")
        if state is None:
            continue
        row = project_row({
            **state,
            "id": entry.name,
            "status": str(state.get("status") or "unknown"),
            "started_at": _as_iso(state.get("started_at")),
            "completed_at": _as_iso(state.get("completed_at")) if not job_dirs else None,
            "wave_id": str(state["wave_id"]) if state.get("wave_id") else "",
            "task_ref": (_job_task_ref(entry, known) if job_dirs
                         else plan_task_ref(entry.name, known)),
        })
        row.update({
            "_pid": state.get("pid") if isinstance(state.get("pid"), int) else None,
            "_last_activity": _mtime_or_none(entry / "state.json"),
            "_process_identity": (state.get("process_started_at"), state.get("process_host")),
        })
        if job_dirs:
            if row["status"] == "running":
                from snodo.infrastructure.cloud_plan_progress import plan_job_progress
                row.update(plan_job_progress(entry, runs_dir.parent / "plans"))
            if row["status"] == "running":
                from snodo.infrastructure.job_progress import job_progress
                row.update(job_progress(entry))
        rows.append(row)
    return rows


def _pid_alive(pid: Any) -> Optional[bool]:
    """Best-effort signal-0 probe, matching the dashboard's semantics."""
    if pid is None:
        return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (ValueError, OSError):
        return None
    return True


def _run_is_stale(row: dict, now: float) -> bool:
    """Whether a non-terminal run has neither a live pid nor recent activity."""
    status = row.get("status")
    if status in _SETTLED_RUN_STATUSES or status == _PENDING_TASK_STATUS:
        return False
    activity = row.get("_last_activity")
    started_at, host = row.get("_process_identity", (None, None))
    if started_at is not None:
        matches = process_identity_matches(row.get("_pid"), started_at, host)
        if matches is True:
            return False
        return activity is None or now - activity >= _STALE_AFTER_SECONDS
    if _pid_alive(row.get("_pid")) is True:
        return False
    return activity is None or now - activity >= _STALE_AFTER_SECONDS


def _job_task_ref(job_dir: Path, known: set[str] | None = None) -> str:
    """The plan task id a job ran, as ``JobManager`` resolves it; "" if none.

    A plan-run row owns no single task (``plan_name`` set), so it links to
    nothing, mirroring ``_summarize_job``. Only ids are read from task.json;
    the description — the task spec — is never touched. Retry and recovery
    suffixes are stripped, preserving ids the plans declare.
    """
    task = _read_json(job_dir / "task.json") or {}
    if task.get("plan_name"):
        return ""
    return plan_task_ref(str(task.get("task_id") or task.get("retry_task_id") or ""), known)


def _last_audit_event(audit_path: Path) -> Optional[LivenessAuditEvent]:
    """The last well-formed audit line: its event_type and timestamp."""
    try:
        with open(audit_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - _TAIL_BYTES))
            raw = f.read()
    except (FileNotFoundError, OSError):
        return None
    lines = raw.decode("utf-8", errors="replace").splitlines()
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("event_type"):
            return {
                "event_type": str(event["event_type"]),
                "timestamp": str(event.get("timestamp") or ""),
            }
    return None


def _mtime_or_none(path: Path) -> Optional[float]:
    """A record file's mtime, or None when it cannot be read."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _iso_epoch(value: Any) -> Optional[float]:
    """Epoch seconds of an ISO timestamp string; None when absent or unparseable."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _last_activity_at(
    root: Path, last_event: Optional[LivenessAuditEvent],
) -> Optional[str]:
    """When something last happened in this session, across everything the
    snapshot reports — not only what the audit log recorded (Fixes #324).

    ``last_event`` answers "when was the last decision recorded". A plan or
    task status write changes what is running and appends no audit event, so
    the audit tail can sit hours behind the very change that woke the push.
    The evidence of a status write is already on disk — the mtime of the file
    the write rewrote — so the newest of the plan ``status.json`` and task/job
    ``state.json`` mtimes, and the audit tail's own timestamp, is when this
    session last did something. Nothing is stored to make the clock move: the
    same records the snapshot already reports carry it, and no audit event is
    appended here (the audit log stays the governance record it is).
    """
    snodo_dir = root / ".snodo"
    epochs: list = []
    for runs_dir, job_dirs in (
        (snodo_dir / "tasks", False), (snodo_dir / "jobs", True),
    ):
        if runs_dir.is_dir():
            for entry in runs_dir.iterdir():
                if not entry.is_dir():
                    continue
                if job_dirs and not entry.name.startswith("j_"):
                    continue
                epoch = _mtime_or_none(entry / "state.json")
                if epoch is not None:
                    epochs.append(epoch)
    plans_dir = snodo_dir / "plans"
    if plans_dir.is_dir():
        for plan_path in plans_dir.iterdir():
            epoch = _mtime_or_none(plan_path / "status.json")
            if epoch is not None:
                epochs.append(epoch)
    audit_epoch = _iso_epoch((last_event or {}).get("timestamp"))
    if audit_epoch is not None:
        epochs.append(audit_epoch)
    if not epochs:
        return None
    return datetime.fromtimestamp(max(epochs), UTC).isoformat()


def _anything_running(
    plans: list[LivenessPlan],
    tasks: list[LivenessTask | LivenessJob],
    jobs: list[LivenessTask | LivenessJob],
) -> bool:
    """True when the session has a state worth publishing.

    A plan that started or a task/job record: a session with nothing running
    has no liveness to carry and must not push at all (Fixes #291). Terminal
    statuses count — "the run finished" is a true snapshot — but the
    *absence* of any record is not. The audit tail is deliberately not a
    gate: it is project history, and yesterday's events must not make a
    today-idle session look like it has something to report.
    """
    return bool(plans or tasks or jobs)


# ---------------------------------------------------------------------------
# Audit-driven triggering
# ---------------------------------------------------------------------------


def _on_audit_event(event: Any, audit_log: Any) -> None:
    """Audit listener: push when a transition that changes *what is running*
    is appended in this process (Fixes #291).

    Inert until :func:`install` arms it: the registration is process-global,
    and a utility that appends one audit event (``snodo audit verify``, a
    dashboard refresh writing a diagnostic) is not a run and must not start
    network chatter. Cheap by contract once armed: membership test, throttle
    check, thread start. The append path wraps listener failures, so nothing
    raised here can break the attestation.
    """
    try:
        if not _ARMED:
            return
        event_data = getattr(event, "data", None)
        event_data = event_data if isinstance(event_data, dict) else {}
        event_type = getattr(event, "event_type", "")
        if event_type not in TRIGGER_EVENTS:
            return
        session_id = event_data.get("session_id")
        project_root = _project_root_from_log(audit_log)
        if not project_root:
            return
        if not session_id:
            session_id = _active_session_id(project_root)
        if not session_id:
            return
        from snodo.infrastructure.cloud_delivery import cloud_delivery_skip_reason
        # Scope the policy to this session, not the project's full history.
        if cloud_delivery_skip_reason(audit_log, session_id=str(session_id)):
            return
        request_liveness_push(
            str(session_id), project_root,
            force=event_type in _THROTTLE_BYPASS_EVENTS,
        )
    except Exception as exc:  # noqa: BLE001 — an observer never breaks an append
        _logger.debug("liveness audit listener skipped: %s", exc)


def _project_root_from_log(audit_log: Any) -> str:
    """Derive the project root from an audit log path (``<root>/.snodo/audit.log``)."""
    log_path = getattr(audit_log, "log_path", None)
    if not log_path:
        return ""
    parent = Path(log_path).parent
    if parent.name == ".snodo":
        return str(parent.parent)
    return ""


def _active_session_id(project_root: str) -> str:
    """The active-session pointer for *project_root*, preferring the current mode."""
    try:
        from snodo.infrastructure.state import read_state
        state = read_state(project_root)
        pointers = state.active_session or {}
        if not pointers:
            return ""
        sid = pointers.get(state.current_mode)
        return sid or sorted(pointers.values())[0]
    except Exception as exc:  # noqa: BLE001 — never fatal: a push is opportunistic
        _logger.debug("liveness: no active session for %s: %s", project_root, exc)
        return ""


_INSTALLED = False
_ARMED = False
_ARM_COUNT = 0
_INSTALL_LOCK = threading.Lock()


#: Per-process audit-log cache for the delivery skip decision. Keyed by log
#: path and validated by the file's identity/size/timestamps: an unchanged log
#: is parsed once, while an append from this process or another writer moves
#: the signature and forces a fresh load. Guards construction so concurrent
#: liveness callers do not parse the same log twice.
_audit_cache_lock = threading.Lock()
_audit_cache: dict[str, tuple[tuple, Any]] = {}


def _audit_file_signature(path: Path) -> tuple:
    """Cheap change detector for one audit log file."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return ("missing",)
    return (
        stat.st_dev, stat.st_ino, stat.st_size,
        stat.st_mtime_ns, stat.st_ctime_ns,
    )


def _delivery_audit_log(project_root: str) -> Any:
    """The audit log backing the delivery skip check, parsed once per change."""
    from snodo.infrastructure.audit import AuditLog

    path = Path(project_root) / ".snodo" / "audit.log"
    key = str(path)
    signature = _audit_file_signature(path)
    with _audit_cache_lock:
        cached = _audit_cache.get(key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        try:
            audit_log = AuditLog(key)
        except Exception as exc:  # noqa: BLE001 — liveness is opportunistic
            _logger.debug("liveness: could not inspect delivery policy: %s", exc)
            return None
        _audit_cache[key] = (signature, audit_log)
        return audit_log


def _delivery_skip_reason(project_root: str, session_id: str, *, include_mock: bool = False) -> Optional[str]:
    """Apply the shared run-level cloud-delivery exclusion to liveness."""
    from snodo.infrastructure.cloud_delivery import cloud_delivery_skip_reason

    try:
        audit_log = _delivery_audit_log(project_root)
    except Exception as exc:  # noqa: BLE001 — liveness is opportunistic
        _logger.debug("liveness: could not inspect delivery policy: %s", exc)
        audit_log = None
    return cloud_delivery_skip_reason(audit_log, session_id=session_id, include_mock=include_mock)


def note_transition(
    project_root: str,
    session_id: Optional[str] = None,
    force: bool = False,
) -> None:
    """Explicit liveness-change seam for writers outside the audit path.

    A plan/task status write changes *what is running* without necessarily
    appending an audit event, so whoever writes it says so here. Resolves the
    session from the active pointer when the caller does not name one, and
    never raises: liveness reporting is opportunistic, its failure must not
    surface through the thing that was merely reporting on.
    """
    try:
        if not _sync_gate_open():
            return
        sid = session_id or _active_session_id(str(project_root))
        if sid and not _delivery_skip_reason(str(project_root), sid):
            request_liveness_push(sid, str(project_root), force=force)
    except Exception as exc:  # noqa: BLE001 — never fatal
        _logger.debug("liveness: note_transition skipped: %s", exc)


def install() -> None:
    """Arm liveness for this process (Fixes #291).

    Registers the audit listener (once — it is a process-global registry) and
    arms it, so engine transitions appended here start pushes. Every push
    still passes the sync gate, so with ``cloud.sync_enabled`` off the
    listener returns without any network call, anywhere. Each call owns one
    arm so overlapping run lifecycles can release independently.
    """
    global _INSTALLED, _ARMED, _ARM_COUNT
    with _INSTALL_LOCK:
        if not _INSTALLED:
            from snodo.infrastructure.audit import register_event_listener
            register_event_listener(_on_audit_event)
            _INSTALLED = True
        _ARM_COUNT += 1
        _ARMED = True


def uninstall() -> None:
    """Release one process liveness arm, keeping overlapping runs armed."""
    global _ARMED, _ARM_COUNT
    with _INSTALL_LOCK:
        _ARM_COUNT = max(0, _ARM_COUNT - 1)
        _ARMED = _ARM_COUNT > 0
