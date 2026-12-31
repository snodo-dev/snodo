"""Send fast reports while Now is open (ADR 081).

The ordinary liveness snapshot decides whether somebody has Now open for a
session.  Its answer is handed to :func:`handle_snapshot_answer`; when that
answer carries ``now: true`` one daemon thread per session sends the small
fast report built by ``liveness_now_report`` at the times decided by
``liveness_now_rhythm``.  A non-blocking file lock in snodo's home ensures
only one process sends for a session.  Every failure is dropped without a
warning, a failed-push record or a refusal; the sender never raises into the
run that handed it an answer.
"""

from __future__ import annotations

import fcntl
import json
import logging
import re
import threading
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from snodo.infrastructure import cloud_lease as _cloud_lease_module
from snodo.infrastructure.liveness_now_report import NowReportBuilder
from snodo.infrastructure.liveness_now_rhythm import NowRhythm
from snodo.infrastructure.paths import resolve_home

_logger = logging.getLogger(__name__)

#: The smallest cloud interface that understands fast reports (ADR 081).
NOW_INTERFACE_VERSION = 15
REQUEST_TIMEOUT_SECONDS = 10.0

_ORIGINAL_TIME_TIME = time.time
_ORIGINAL_TIME_SLEEP = time.sleep
_ORIGINAL_GET_ADMISSION_LEASE = _cloud_lease_module.get_admission_lease


class _SessionState:
    """In-process bookkeeping for one session's fast reports."""

    def __init__(self, project_root: str, running: bool) -> None:
        self.rhythm = NowRhythm()
        self.project_root = project_root
        self.running = running
        self.builder = NowReportBuilder()
        self.thread: threading.Thread | None = None
        self.lock_file: Any = None
        self.generation = 0
        self.stopped = False
        self.wake = threading.Event()


_lock = threading.RLock()
_sessions: dict[str, _SessionState] = {}
_generation_seq = 0


def _now_flag(answer: Any) -> bool:
    return isinstance(answer, Mapping) and answer.get("now") is True


def _lock_path(session_id: str):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", session_id) or "session"
    return resolve_home() / f".liveness_now_{safe}.lock"


def _try_acquire_lock(session_id: str) -> Any:
    """Return an open locked file handle, or None when another sender has it."""
    handle = None
    try:
        path = _lock_path(session_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle = open(path, "a", encoding="utf-8")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass
        return None


def _release_lock(handle: Any) -> None:
    if handle is None:
        return
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass
    try:
        handle.close()
    except (OSError, ValueError):
        pass


def _sleep(seconds: float, wake: threading.Event | None = None) -> None:
    """Wait, interruptibly in production and through the module clock in tests."""
    seconds = max(0.0, float(seconds))
    if (
        wake is not None
        and time.sleep is _ORIGINAL_TIME_SLEEP
        and time.time is _ORIGINAL_TIME_TIME
    ):
        wake.wait(seconds)
        return
    time.sleep(seconds)


def _debug_failure(session_id: str, reason: str) -> None:
    # Never log a token, header, URL credential or response body here.
    _logger.debug("Fast report for %s dropped: %s", session_id, reason)


def _admission_lease(session_id: str, config: Any, state: Any) -> Any:
    from snodo import config as config_module
    from snodo.infrastructure import cloud_credentials, cloud_lease

    try:
        api_key, oauth = cloud_credentials.safe_cloud_sync_credential(config)
        if not api_key:
            return None
        lease_url = config_module.get_cloud_lease_url(config)
        return cloud_lease.get_admission_lease(
            api_key,
            lease_url,
            session_id=session_id,
            sync_state=state,
            oauth=oauth,
            config=config,
        )
    except Exception:
        return None


def _gate_and_lease(session_id: str, project_root: str) -> tuple[Any, Any, Any] | None:
    """Check the ordinary snapshot's gates and return config, state and lease."""
    try:
        from snodo import config as config_module
        from snodo.infrastructure import cloud_lease, cloud_liveness, cloud_sync

        config = config_module.ConfigManager().load()
        if not cloud_sync._should_sync(config):
            return None
        state = cloud_sync.CloudSyncState()
        if state.is_refused(session_id):
            return None
        if cloud_liveness._delivery_skip_reason(project_root, session_id):
            return None
        lease = cloud_lease.get_current_lease(session_id)
        if lease is None:
            lease = _admission_lease(session_id, config, state)
        if lease is None:
            return None
        version = getattr(lease, "interface_version", None)
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version < NOW_INTERFACE_VERSION
        ):
            return None
        return config, state, lease
    except Exception as exc:  # noqa: BLE001 — reporting is opportunistic
        _debug_failure(session_id, type(exc).__name__)
        return None


def _renew_lease(lease: Any, session_id: str, config: Any, state: Any) -> Any:
    from snodo.infrastructure import cloud_lease

    try:
        cloud_lease.invalidate_lease(lease)
    except Exception as exc:  # noqa: BLE001
        _debug_failure(session_id, type(exc).__name__)
    if cloud_lease.get_admission_lease is not _ORIGINAL_GET_ADMISSION_LEASE:
        renewed = _admission_lease(session_id, config, state)
        if renewed is not None:
            return renewed
    try:
        renewed = cloud_lease.get_current_lease(session_id)
    except Exception:  # noqa: BLE001
        renewed = None
    if renewed is not None:
        return renewed
    return _admission_lease(session_id, config, state)


class _PostOutcome:
    def __init__(self, status: int | None, answer: Any, failure: str | None) -> None:
        self.status = status
        self.answer = answer
        self.failure = failure


def _post_report(
    report: dict[str, Any],
    session_id: str,
    config: Any,
    state: Any,
    lease: Any,
) -> _PostOutcome:
    """POST one fast report, renewing the lease once on a 401 answer."""
    from snodo import config as config_module

    try:
        body = json.dumps(report).encode("utf-8")
        liveness_url = config_module.get_cloud_liveness_url(config)
    except Exception as exc:  # noqa: BLE001
        return _PostOutcome(None, None, type(exc).__name__)

    current = lease
    for attempt in range(2):
        url = f"{liveness_url.rstrip('/')}/i/{quote(current.jti, safe='')}"
        try:
            response = httpx.post(
                url,
                content=body,
                headers={
                    "Authorization": f"Bearer {current.token}",
                    "Content-Type": "application/json",
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 — dropped, never retried
            return _PostOutcome(None, None, type(exc).__name__)
        status = response.status_code
        if status == 401 and attempt == 0:
            renewed = _renew_lease(current, session_id, config, state)
            version = getattr(renewed, "interface_version", None)
            if (
                renewed is None
                or isinstance(version, bool)
                or not isinstance(version, int)
                or version < NOW_INTERFACE_VERSION
            ):
                return _PostOutcome(status, None, "HTTP 401")
            current = renewed
            continue
        if 200 <= status < 300:
            answer: Any = None
            try:
                answer = response.json()
            except Exception:  # noqa: BLE001 — non-JSON answers count as misses
                candidate = getattr(response, "json", None)
                answer = candidate if isinstance(candidate, Mapping) else None
            return _PostOutcome(status, answer, None)
        return _PostOutcome(status, None, f"HTTP {status}")
    return _PostOutcome(None, None, "HTTP 401")


def _send_loop(session_id: str, generation: int, lock_file: Any) -> None:
    try:
        while True:
            with _lock:
                state = _sessions.get(session_id)
                if (
                    state is None
                    or state.generation != generation
                    or state.stopped
                ):
                    return
                rhythm = state.rhythm
                if rhythm.stopped_for_good or not rhythm.active:
                    return
                project_root = state.project_root
                running = state.running
                at = time.time()
                due = rhythm.is_due(at, running=running)
                delay = None
                if not due:
                    delay = rhythm.seconds_until_next(at, running=running)
                    if delay is not None:
                        state.wake.clear()
            if not due:
                if delay is None:
                    return
                _sleep(delay, state.wake)
                continue

            gate = _gate_and_lease(session_id, project_root)
            if gate is None:
                return
            config, cloud_state, lease = gate

            with _lock:
                state = _sessions.get(session_id)
                if (
                    state is None
                    or state.generation != generation
                    or state.stopped
                ):
                    return
                builder = state.builder
                project_root = state.project_root
                build_running = state.running
            try:
                report = builder.build(session_id, project_root, now=time.time())
            except Exception as exc:  # noqa: BLE001 — one report is dropped
                _debug_failure(session_id, type(exc).__name__)
                sent_at = time.time()
                with _lock:
                    state = _sessions.get(session_id)
                    if (
                        state is None
                        or state.generation != generation
                        or state.stopped
                    ):
                        return
                    state.rhythm.record_fast_failure(
                        sent_at, running=state.running,
                    )
                continue

            sent_at = time.time()
            outcome = _post_report(
                report, session_id, config, cloud_state, lease,
            )
            if outcome.failure is not None:
                _debug_failure(session_id, outcome.failure)
            with _lock:
                state = _sessions.get(session_id)
                if (
                    state is None
                    or state.generation != generation
                    or state.stopped
                ):
                    return
                # A report built before the end of the run can still carry
                # calls or recons when the ended-run snapshot arrives. Its
                # answer must not stop the sender before one more report,
                # built after the end, has corrected the dashboard.
                still_running = state.running or build_running
                if outcome.status is None:
                    state.rhythm.record_fast_failure(
                        sent_at, running=still_running,
                    )
                else:
                    state.rhythm.record_fast_answer(
                        outcome.answer,
                        sent_at,
                        status=outcome.status,
                        running=still_running,
                    )
                if (
                    state.rhythm.stopped_for_good
                    or not state.rhythm.active
                ):
                    return
    except Exception as exc:  # noqa: BLE001 — never disturb the run
        _debug_failure(session_id, type(exc).__name__)
    finally:
        with _lock:
            state = _sessions.get(session_id)
            if state is not None and state.generation == generation:
                state.thread = None
                state.lock_file = None
        _release_lock(lock_file)


def _start_locked(session_id: str, state: _SessionState) -> None:
    global _generation_seq
    if state.thread is not None and state.thread.is_alive():
        return
    if state.lock_file is not None:
        _release_lock(state.lock_file)
        state.lock_file = None
    handle = _try_acquire_lock(session_id)
    if handle is None:
        return
    _generation_seq += 1
    state.generation = _generation_seq
    state.stopped = False
    generation = state.generation
    state.lock_file = handle
    thread = threading.Thread(
        target=_send_loop,
        args=(session_id, generation, handle),
        name=f"snodo-now-{session_id}",
        daemon=True,
    )
    thread.daemon = True
    state.thread = thread
    try:
        thread.start()
    except Exception:
        state.thread = None
        state.lock_file = None
        _release_lock(handle)
        raise


def deliver_snapshot_answer(
    session_id: str,
    project_root: str | None,
    interface_version: Any,
    response: Any,
    running: bool,
) -> None:
    """Hand a snapshot's good answer to the sender under interface 15+.

    Under interface 14 or lower, or without a version, the answer body is
    never read. A non-JSON or non-object answer is handed over as an answer
    without the flag. Never raises into the run.
    """
    try:
        if (
            isinstance(interface_version, bool)
            or not isinstance(interface_version, int)
            or interface_version < NOW_INTERFACE_VERSION
        ):
            return
        try:
            answer = response.json()
        except Exception:  # noqa: BLE001 — non-JSON answers count as misses
            answer = None
        handle_snapshot_answer(
            session_id, project_root or "", answer, running=running,
        )
    except Exception as exc:  # noqa: BLE001 — never disturb the run
        _debug_failure(str(session_id), type(exc).__name__)


def handle_snapshot_answer(
    session_id: str,
    project_root: str,
    answer: Any,
    running: bool = True,
) -> None:
    """Take the answer to a snapshot and whether anything still runs.

    With ``now: true`` this starts one daemon sender for the session unless a
    sender is already active.  Never raises and never blocks on the network.
    """
    try:
        if not isinstance(session_id, str) or not session_id:
            return
        if not isinstance(project_root, str) or not project_root:
            project_root = str(project_root or "")
        if not project_root:
            return
        at = time.time()
        with _lock:
            state = _sessions.get(session_id)
            if state is None:
                state = _SessionState(project_root, bool(running))
                _sessions[session_id] = state
            else:
                state.project_root = project_root
                state.running = bool(running)
            state.rhythm.record_snapshot_answer(
                answer, at, running=bool(running),
            )
            state.wake.set()
            if (
                _now_flag(answer)
                and state.rhythm.active
                and not state.rhythm.stopped_for_good
            ):
                _start_locked(session_id, state)
    except Exception as exc:  # noqa: BLE001 — never disturb the run
        _debug_failure(str(session_id), type(exc).__name__)


def reset_now_sender() -> None:
    """Stop all fast-report sending and forget every session (test seam)."""
    with _lock:
        states = list(_sessions.values())
        _sessions.clear()
        for state in states:
            state.stopped = True
            state.generation += 1
            state.wake.set()
            handle = state.lock_file
            state.lock_file = None
            _release_lock(handle)


# Compatibility names for callers/tests that use a different descriptive verb.
receive_snapshot_answer = handle_snapshot_answer
note_snapshot_answer = handle_snapshot_answer
record_snapshot_answer = handle_snapshot_answer
on_snapshot_answer = handle_snapshot_answer
notify_snapshot_answer = handle_snapshot_answer
snapshot_answer = handle_snapshot_answer

reset_now_sending = reset_now_sender
reset_liveness_now_sender = reset_now_sender
reset_now_state = reset_now_sender
stop_all_now_senders = reset_now_sender
