"""Append-only audit log with cryptographic hash chain.

Implements INV4 from Section 4.5 Runtime State.
Events are immutable and form a verifiable chain.
Thread-safe: a single lock wraps both in-memory append and disk write.
Process-safe: an exclusive file lock (``fcntl.flock``) serialises appends
across processes, and the next sequence is derived from the file's last line,
never from process-local memory (Fixes #114).
"""

import hashlib
import json
import logging
import threading
import time
from datetime import datetime, UTC, timedelta
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, asdict
import os
import copy
import re
import tempfile
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platform
    fcntl = None


from snodo.core.interfaces import AuditError

_logger = logging.getLogger(__name__)

# Local audit event shapes that are intentionally not part of the cloud ingest
# contract yet. A later cloud-interface revision can publish them separately.
_LOCAL_EVENT_DATA_KEYS: dict[str, tuple[str, ...]] = {
    "recon_started": (
        "recon_id", "query", "paths", "agent_count", "agent_models",
        "session_id", "created_at",
    ),
    "recon_completed": (
        "recon_id", "status", "succeeded_agents", "failed_agents",
        "duration", "completed_at", "summary",
        "usage", "answers",
    ),
    "intent_recorded": ("intent_id", "issue", "supersedes"),
    "retry_worktree_continued": (
        "prior_job_id", "prior_task_id", "prior_commit", "fresh_start",
        "fallback_to_main",
    ),
}

# The two recon events may also describe a running review (interface 16).
# They carry these fields only for a review; a recon event keeps its shape.
_REVIEW_EVENT_DATA_KEYS: dict[str, tuple[str, ...]] = {
    "recon_started": (
        *_LOCAL_EVENT_DATA_KEYS["recon_started"],
        "kind", "base", "head", "pull_request", "origin",
    ),
    "recon_completed": (
        *_LOCAL_EVENT_DATA_KEYS["recon_completed"],
        "kind", "finding_count",
    ),
}


_RECOVERY_GUIDANCE = (
    "Inspect the log, truncate it deliberately, or archive it and start a "
    "new chain. snodo will not auto-repair the audit log."
)

#: How long append_event blocks waiting for the exclusive file lock before
#: failing loudly. The audit log is the attestation; a writer that cannot get
#: the lock must not silently proceed (Fixes #114).
_LOCK_TIMEOUT = 10.0

# Rotate old or large logs on the next append. Kept as module defaults rather
# than user configuration so every writer applies the same policy.
_AUDIT_ROTATE_AGE = timedelta(days=7)
_AUDIT_ROTATE_SIZE = 256 * 1024 * 1024

# Leave ample room below the cloud ingest's single-event ceiling.
_AUDIT_EVENT_BYTE_BUDGET = 256 * 1024
_AUDIT_TAIL_READ_BYTES = 64 * 1024
_TRUNCATION_MARKER = "… [truncated: {removed} bytes removed]"


def _capped_event_data(data: Dict[str, Any], event_type: str, project_id: str) -> Dict[str, Any]:
    """Return data fitting the audit-event budget, marking every trimmed string."""
    capped = copy.deepcopy(data)

    def encoded_size() -> int:
        payload = {"event_type": event_type, "project_id": project_id, "data": capped}
        return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    if encoded_size() <= _AUDIT_EVENT_BYTE_BUDGET:
        return capped

    strings: list[tuple[int, int, list[Any], Any, str]] = []

    def collect(value: Any, path: list[Any]) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                collect(child, [*path, key])
        elif isinstance(value, list):
            for index, child in enumerate(value):
                collect(child, [*path, index])
        elif isinstance(value, str):
            strings.append((len(path), len(value.encode("utf-8")), path, None, value))

    collect(capped, [])
    strings.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for _, _, path, _, original in strings:
        parent = capped
        for key in path[:-1]:
            parent = parent[key]
        key = path[-1]
        original_bytes = original.encode("utf-8")
        # Shrink this field by just enough, then continue with the next largest
        # field if required. Byte slicing preserves valid UTF-8.
        excess = encoded_size() - _AUDIT_EVENT_BYTE_BUDGET
        marker = _TRUNCATION_MARKER.format(removed=0)
        keep_bytes = max(
            0,
            len(original_bytes) - excess - len(marker.encode("utf-8")) - 1024,
        )
        prefix = original_bytes[:keep_bytes].decode("utf-8", errors="ignore")
        removed = len(original_bytes) - len(prefix.encode("utf-8"))
        parent[key] = prefix + _TRUNCATION_MARKER.format(removed=removed)
    return capped

#: Post-append observers, registered via ``register_event_listener``. Each is
#: called with ``(event, audit_log)`` after a successful append, outside the
#: append lock, and its failures are swallowed: an observer is a side effect
#: of the attestation, never a condition of it. Observers must be cheap and
#: non-blocking — the append happens on the run's critical path (Fixes #291).
_event_listeners: list = []


def register_event_listener(listener) -> None:
    """Register *listener(event, audit_log)* to run after each successful append.

    Idempotent: registering the same callable twice is a no-op.
    """
    if listener not in _event_listeners:
        _event_listeners.append(listener)


class _NullContext:
    """No-op context manager for platforms without ``fcntl``."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@dataclass
class AuditEvent:
    """Single event in the audit log."""
    sequence: int
    timestamp: str
    event_type: str
    project_id: str
    data: Dict[str, Any]
    previous_hash: str
    event_hash: str


@dataclass(frozen=True)
class ChainStatus:
    """Outcome of :meth:`AuditLog.verify_chain_detailed`.

    ``valid`` mirrors the boolean contract of :meth:`AuditLog.verify_chain`.
    ``reason`` is a stable machine-readable code and ``detail`` a human sentence
    naming *where* the chain broke and why — the ``verify_chain`` bool can fail
    but cannot tell an operator what happened, which is inadequate for the
    system's central integrity claim. ``sequence`` is the offending event index
    when one is known. All are empty/``None`` on a valid chain.
    """
    valid: bool
    event_count: int
    reason: str = ""
    detail: str = ""
    sequence: Optional[int] = None


class AuditLog:
    """Append-only event logger with cryptographic hash chain.

    Events form a blockchain-style chain where each event's hash
    depends on the previous event's hash, ensuring immutability.

    Thread safety: a single Lock wraps BOTH the in-memory append
    and the disk write in one critical section.

    Process safety: an exclusive ``fcntl.flock`` on the log file serialises
    appends across processes. The next sequence and previous hash are derived
    from the file's last line under the lock — never from process-local
    memory — so two processes appending concurrently cannot both write "their"
    next sequence (Fixes #114). The in-memory ``events`` list is a cache only.

    Lock acquisition: blocks up to ``_LOCK_TIMEOUT`` seconds for the exclusive
    lock, then raises ``AuditError``. It never silently proceeds without the
    lock — the audit log is the attestation.

    Disk failure handling: retry once after 100ms, then warn to
    stderr. No in-memory buffer (would create undetectable audit
    gaps on crash).
    """

    def __init__(self, log_path: str = ".snodo/audit.log", project_id: str = ""):
        """Initialize audit log.

        Args:
            log_path: Path to audit log file
            project_id: Optional project identifier
        """
        self.log_path = Path(log_path)
        if not project_id:
            project_id = _resolve_project_id_for_log(self.log_path)
        self._project_id = project_id
        self.events: List[AuditEvent] = []
        self._legacy_sequences: set[int] = set()
        self._lock = threading.Lock()
        self._load_ok = False
        self._load_existing_log()
        self._load_ok = True

    def append_event(self, event_type: str, data: Dict[str, Any]) -> AuditEvent:
        """Append a new event to the log.

        Thread-safe and process-safe: acquires the in-process lock, then an
        exclusive file lock (``fcntl.flock``), re-reads the file's last line
        to derive the true sequence and previous hash, writes, and releases.
        The in-memory ``events`` list is a cache only — it is never the source
        of the next sequence (Fixes #114).

        Args:
            event_type: Type of event (e.g., "dispatch", "validate")
            data: Event data dictionary

        Returns:
            The created AuditEvent

        Raises:
            AuditError: If disk write fails after retry, if the log was not
                loaded cleanly (appending onto an unverified chain is refused),
                or if the exclusive file lock cannot be acquired within
                ``_LOCK_TIMEOUT`` seconds.
        """
        with self._lock:
            if not self._load_ok:
                raise AuditError(
                    f"Refusing to append to audit log {self.log_path}: the log "
                    f"did not load cleanly. {_RECOVERY_GUIDANCE}"
                )
            if not self._project_id:
                self._project_id = _resolve_default_project_id()
            with self._exclusive_file_lock():
                self._rotate_if_needed()
                # Derive the true sequence from the file, not from memory: a
                # concurrent process may have appended since this instance
                # loaded (Fixes #114).
                sequence, previous_hash = self._read_tail_state()
                timestamp = datetime.now(UTC).isoformat()
                data = _capped_event_data(data, event_type, self._project_id)

                event_hash = self._compute_hash(
                    sequence, timestamp, event_type, data, previous_hash, self._project_id
                )

                event = AuditEvent(
                    sequence=sequence,
                    timestamp=timestamp,
                    event_type=event_type,
                    project_id=self._project_id,
                    data=data,
                    previous_hash=previous_hash,
                    event_hash=event_hash,
                )

                # Disk first — if this raises, memory stays consistent
                self._safe_append_to_disk(event)
                self.events.append(event)

        # Observers run outside the lock and never break the append (Fixes #291).
        for listener in list(_event_listeners):
            try:
                listener(event, self)
            except Exception:  # noqa: BLE001 — an observer failure is never fatal
                _logger.debug("audit event listener failed", exc_info=True)

        return event

    def get_history(self, event_type: Optional[str] = None) -> List[AuditEvent]:
        """Get audit event history (consistent snapshot under lock).

        Args:
            event_type: Optional filter by event type

        Returns:
            List of audit events (filtered if event_type provided)
        """
        with self._lock:
            if event_type is None:
                return self.events.copy()
            return [e for e in self.events if e.event_type == event_type]

    def iter_history(self):
        """Stream events across archives and the active log, oldest first."""
        yield from iter_audit_history(self.log_path)

    def verify_chain(self) -> bool:
        """Verify integrity of the hash chain.

        Validates the in-memory chain and confirms it agrees with the file on
        disk. If the file contains events beyond those loaded into memory (for
        example, after a truncated load), the chain is reported invalid rather
        than certifying a record that no longer matches disk.

        Returns:
            True if chain is valid, False if tampered or file/memory diverge
        """
        return self.verify_chain_detailed().valid

    def verify_chain_detailed(self) -> ChainStatus:
        """Verify the hash chain and report *where* it broke, not just that it did.

        Same checks and the same verdict as :meth:`verify_chain` (which now
        delegates here — one implementation, no divergence), but returns a
        :class:`ChainStatus` naming the first offending check so an operator
        told "the chain is invalid" can also see the reason and position.
        """
        if self._archive_paths():
            return self._verify_archived_chain()
        if not self._load_ok:
            return ChainStatus(
                False, len(self.events), "load_incomplete",
                "The audit log did not load cleanly (a truncated or interrupted "
                "load); refusing to certify a record that cannot be trusted.",
            )

        count = len(self.events)
        if count == 0:
            return ChainStatus(True, 0)

        if self.events[0].previous_hash != "0" * 64:
            return ChainStatus(
                False, count, "genesis_hash",
                "The first event's previous_hash is not the genesis sentinel; the "
                "start of the chain has been altered.", sequence=0,
            )

        for i, event in enumerate(self.events):
            if event.sequence != i:
                return ChainStatus(
                    False, count, "sequence_gap",
                    f"Event at position {i} carries sequence {event.sequence}; "
                    f"expected {i} — an event was inserted or removed.",
                    sequence=event.sequence,
                )

            if i > 0 and event.previous_hash != self.events[i - 1].event_hash:
                return ChainStatus(
                    False, count, "link_break",
                    f"Event {i} does not chain to event {i - 1} — its "
                    f"previous_hash does not match the prior event's hash.",
                    sequence=event.sequence,
                )

            expected_hash = self._compute_hash(
                event.sequence,
                event.timestamp,
                event.event_type,
                event.data,
                event.previous_hash,
                event.project_id,
                include_project_id=event.sequence not in getattr(
                    self, "_legacy_sequences", set()
                ),
            )
            if event.event_hash != expected_hash:
                return ChainStatus(
                    False, count, "event_hash_mismatch",
                    f"Event {i}'s hash does not match its contents — the event "
                    f"was modified after it was written.",
                    sequence=event.sequence,
                )

        file_status = self._compare_file_to_memory()
        if not file_status.valid:
            return ChainStatus(
                False, count, file_status.reason, file_status.detail,
                file_status.sequence,
            )

        return ChainStatus(True, count)


    def _archive_paths(self) -> list[Path]:
        pattern = re.compile(re.escape(self.log_path.name) + r"\.(\d{4})-w(\d{2})(?:\.(\d+))?$")
        archives = []
        for path in self.log_path.parent.glob(self.log_path.name + ".*-w*"):
            match = pattern.fullmatch(path.name)
            if match:
                archives.append(((int(match[1]), int(match[2]), int(match[3] or 0), path.name), path))
        return [path for _, path in sorted(archives)]

    def _verify_archived_chain(self) -> ChainStatus:
        sequence, previous_hash, count = 0, "0" * 64, 0
        for path in (*self._archive_paths(), self.log_path):
            if not path.exists():
                continue
            with path.open() as stream:
                for line_no, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        payload = json.loads(line)
                        has_project_id = "project_id" in payload
                        payload.setdefault("project_id", "")
                        event = AuditEvent(**payload)
                    except (json.JSONDecodeError, TypeError) as err:
                        return ChainStatus(False, count, "file_malformed", f"Malformed event in {path} on line {line_no}: {err}")
                    if event.sequence != sequence:
                        return ChainStatus(False, count, "sequence_gap", f"Sequence discontinuity in {path} on line {line_no} (expected {sequence}, got {event.sequence}).", event.sequence)
                    if event.previous_hash != previous_hash:
                        return ChainStatus(False, count, "link_break", f"Hash chain break in {path} on line {line_no}.", event.sequence)
                    if event.event_hash != self._compute_hash(event.sequence, event.timestamp, event.event_type, event.data, event.previous_hash, event.project_id, include_project_id=has_project_id):
                        return ChainStatus(False, count, "event_hash_mismatch", f"Event hash mismatch in {path} on line {line_no}.", event.sequence)
                    sequence += 1
                    previous_hash = event.event_hash
                    count += 1
        return ChainStatus(True, count)

    def _file_matches_memory(self) -> bool:
        """Return True if the on-disk log contains exactly the loaded events."""
        return self._compare_file_to_memory().valid

    def _compare_file_to_memory(self) -> ChainStatus:
        """Compare the on-disk log to the in-memory chain, reporting the first gap.

        Re-reads the file and compares each line's event hash against the
        in-memory chain. Detects events on disk that are not represented in
        memory (e.g. after a truncated load) as well as a file that has been
        truncated or altered since load.
        """
        count = len(self.events)
        if not self.log_path.exists():
            if count == 0:
                return ChainStatus(True, 0)
            return ChainStatus(
                False, count, "file_missing",
                "The audit log file is gone but events are loaded in memory — "
                "the in-memory record has no backing on disk.",
            )

        try:
            with open(self.log_path) as f:
                lines = [line for line in f if line.strip()]
        except OSError as err:
            return ChainStatus(
                False, count, "file_unreadable",
                f"Could not read the audit log: {err}",
            )

        if len(lines) != count:
            return ChainStatus(
                False, count, "file_length_mismatch",
                f"The audit log holds {len(lines)} event(s) but {count} were "
                f"loaded — the record on disk does not match what was verified "
                f"(truncated or extended since load).",
                sequence=min(len(lines), count),
            )

        for i, line in enumerate(lines):
            try:
                event_dict = json.loads(line)
            except json.JSONDecodeError:
                return ChainStatus(
                    False, count, "file_malformed",
                    f"Line {i + 1} of the audit log is not valid JSON.",
                    sequence=i,
                )
            if event_dict.get("event_hash") != self.events[i].event_hash:
                return ChainStatus(
                    False, count, "file_hash_mismatch",
                    f"Line {i + 1} of the audit log does not match the loaded "
                    f"chain at that position.",
                    sequence=i,
                )

        return ChainStatus(True, count)

    def _compute_hash(
        self,
        sequence: int,
        timestamp: str,
        event_type: str,
        data: Dict[str, Any],
        previous_hash: str,
        project_id: str = "",
        *,
        include_project_id: bool = True,
    ) -> str:
        """Compute cryptographic hash for an event."""
        payload = {
            "sequence": sequence,
            "timestamp": timestamp,
            "event_type": event_type,
            "data": data,
            "previous_hash": previous_hash,
        }
        if include_project_id:
            payload["project_id"] = project_id
        payload_bytes = json.dumps(payload, sort_keys=True).encode("utf-8")
        return hashlib.sha256(payload_bytes).hexdigest()

    def _load_existing_log(self) -> None:
        """Load existing log file if it exists.

        Fails loud on any malformed line, hash mismatch, or sequence
        discontinuity — consistent with the append path, which raises
        ``AuditError`` rather than silently dropping data. ``self.events`` is
        only assigned once the whole file has been validated, so a failed load
        leaves the object unusable for appends (see ``append_event``).

        Raises:
            AuditError: If the log cannot be parsed or its chain is broken,
                naming the offending line number and the log path.
        """
        archives = self._archive_paths()
        start_sequence, prior_hash = self._read_archive_tail(archives[-1]) if archives else (0, "0" * 64)
        if not self.log_path.exists():
            return

        loaded: List[AuditEvent] = []
        legacy_sequences: set[int] = set()
        try:
            with open(self.log_path) as f:
                for line_no, line in enumerate(f, start=1):
                    if not line.strip():
                        continue
                    try:
                        event_dict = json.loads(line)
                    except json.JSONDecodeError as err:
                        raise AuditError(
                            f"Failed to load audit log {self.log_path}: "
                            f"malformed JSON on line {line_no}: {err}. "
                            f"{_RECOVERY_GUIDANCE}"
                        ) from err

                    has_project_id = "project_id" in event_dict
                    if not has_project_id:
                        legacy_sequences.add(start_sequence + len(loaded))
                        event_dict["project_id"] = ""

                    try:
                        event = AuditEvent(**event_dict)
                    except TypeError as err:
                        raise AuditError(
                            f"Failed to load audit log {self.log_path}: "
                            f"invalid event on line {line_no}: {err}. "
                            f"{_RECOVERY_GUIDANCE}"
                        ) from err

                    expected_sequence = start_sequence + len(loaded)
                    if event.sequence != expected_sequence:
                        raise AuditError(
                            f"Failed to load audit log {self.log_path}: "
                            f"sequence discontinuity on line {line_no} "
                            f"(expected {expected_sequence}, got {event.sequence}). "
                            f"{_RECOVERY_GUIDANCE}"
                        )

                    expected_previous = (
                        loaded[-1].event_hash if loaded else prior_hash
                    )
                    if event.previous_hash != expected_previous:
                        raise AuditError(
                            f"Failed to load audit log {self.log_path}: "
                            f"hash mismatch on line {line_no} "
                            f"(previous_hash does not match the prior event). "
                            f"{_RECOVERY_GUIDANCE}"
                        )

                    expected_hash = self._compute_hash(
                        event.sequence,
                        event.timestamp,
                        event.event_type,
                        event.data,
                        event.previous_hash,
                        event.project_id,
                        include_project_id=has_project_id,
                    )
                    if event.event_hash != expected_hash:
                        raise AuditError(
                            f"Failed to load audit log {self.log_path}: "
                            f"event hash mismatch on line {line_no}. "
                            f"{_RECOVERY_GUIDANCE}"
                        )

                    loaded.append(event)
        except OSError as err:
            raise AuditError(
                f"Failed to load audit log {self.log_path}: {err}. "
                f"{_RECOVERY_GUIDANCE}"
            ) from err

        self.events = loaded
        self._legacy_sequences = legacy_sequences

    def _exclusive_file_lock(self):
        """Return a context manager holding an exclusive lock on the log file.

        Blocks up to ``_LOCK_TIMEOUT`` seconds for the lock, then raises
        ``AuditError`` — a writer that cannot get the lock must not silently
        proceed (Fixes #114). On platforms without ``fcntl`` (non-POSIX) the
        lock degrades to the in-process lock only; the file is still re-read
        for the true sequence, so cross-process safety is best-effort there.
        """
        if fcntl is None:  # pragma: no cover - non-POSIX platform
            return _NullContext()

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # The sibling lock survives rename of audit.log. Locking only the log
        # inode lets a process that opened it before rotation append to archive.
        lock_file = open(self.log_path.with_name(self.log_path.name + ".lock"), "a")
        f = open(self.log_path, "a")
        try:
            deadline = time.monotonic() + _LOCK_TIMEOUT
            while True:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (BlockingIOError, OSError) as e:
                    if time.monotonic() >= deadline:
                        f.close()
                        lock_file.close()
                        raise AuditError(
                            f"Could not acquire the exclusive lock on audit log "
                            f"{self.log_path} within {_LOCK_TIMEOUT:.0f}s. "
                            "Another snodo process is holding it. Refusing to "
                            "append rather than risk a broken hash chain. "
                            f"{_RECOVERY_GUIDANCE}"
                        ) from e
                    time.sleep(0.01)
        except Exception:
            f.close()
            lock_file.close()
            raise

        # Also lock the current log inode for compatibility with existing
        # external holders, while the stable sidecar is the rotation mutex.
        deadline = time.monotonic() + _LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, OSError) as err:
                if time.monotonic() >= deadline:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                    f.close()
                    lock_file.close()
                    raise AuditError(
                        f"Could not acquire the exclusive lock on audit log "
                        f"{self.log_path} within {_LOCK_TIMEOUT:.0f}s. "
                        "Another snodo process is holding it. Refusing to "
                        f"append rather than risk a broken hash chain. {_RECOVERY_GUIDANCE}"
                    ) from err
                time.sleep(0.01)

        class _Locked:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                finally:
                    try:
                        f.close()
                    finally:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                        lock_file.close()
                return False

        return _Locked()

    def _rotate_if_needed(self) -> None:
        """Move an aged or oversized current log to its oldest event's week."""
        try:
            if not self.log_path.exists():
                return
            size = self.log_path.stat().st_size
            if size == 0:
                return
            with self.log_path.open("rb") as stream:
                first_line = stream.readline()
            oldest = json.loads(first_line)
            timestamp = datetime.fromisoformat(oldest["timestamp"].replace("Z", "+00:00"))
            aged = datetime.now(UTC) - timestamp.astimezone(UTC) > _AUDIT_ROTATE_AGE
            if not aged and size <= _AUDIT_ROTATE_SIZE:
                return
            iso_year, iso_week, _ = timestamp.isocalendar()
            base = self.log_path.with_name(f"{self.log_path.name}.{iso_year}-w{iso_week:02d}")
            archive = base
            suffix = 2
            while archive.exists():
                archive = base.with_name(f"{base.name}.{suffix}")
                suffix += 1
            os.replace(self.log_path, archive)
            self.events.clear()
            self._legacy_sequences.clear()
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as err:
            _logger.warning("Could not rotate audit log %s; continuing to append: %s", self.log_path, err)

    def _read_tail_state(self) -> tuple:
        """Return ``(sequence, previous_hash)`` from the file's last line.

        Re-reads the log under the exclusive lock so the next event chains off
        whatever the last writer actually persisted — never off process-local
        memory (Fixes #114). An empty file yields ``(0, "0"*64)``.
        """
        archives = self._archive_paths()
        archive_state = self._read_archive_tail(archives[-1]) if archives else (0, "0" * 64)
        if not self.log_path.exists() or self.log_path.stat().st_size == 0:
            return archive_state
        # Work backward so append cost is independent of the log's total size.
        # Keep extending the window when an event itself exceeds one chunk.
        with open(self.log_path, "rb") as f:
            position = f.seek(0, os.SEEK_END)
            tail = b""
            while position:
                size = min(_AUDIT_TAIL_READ_BYTES, position)
                position -= size
                f.seek(position)
                tail = f.read(size) + tail
                candidate = tail.rstrip()
                if candidate and (position == 0 or b"\n" in candidate):
                    last_line = candidate.rsplit(b"\n", 1)[-1]
                    break
            else:
                last_line = b""
        if not last_line:
            return 0, "0" * 64
        try:
            event_dict = json.loads(last_line)
        except json.JSONDecodeError as err:
            raise AuditError(
                f"Failed to read the tail of audit log {self.log_path}: "
                f"malformed JSON: {err}. {_RECOVERY_GUIDANCE}"
            ) from err
        return event_dict.get("sequence", 0) + 1, event_dict.get("event_hash", "0" * 64)

    def _read_archive_tail(self, path: Path) -> tuple:
        """Read only the tail of an archive file."""
        with path.open("rb") as stream:
            position = stream.seek(0, os.SEEK_END)
            tail = b""
            while position:
                size = min(_AUDIT_TAIL_READ_BYTES, position)
                position -= size
                stream.seek(position)
                tail = stream.read(size) + tail
                candidate = tail.rstrip()
                if candidate and (position == 0 or b"\n" in candidate):
                    line = candidate.rsplit(b"\n", 1)[-1]
                    break
            else:
                line = b""
        if not line:
            return 0, "0" * 64
        try:
            event = json.loads(line)
        except json.JSONDecodeError as err:
            raise AuditError(f"Malformed tail in audit archive {path}: {err}") from err
        has_project_id = "project_id" in event
        event.setdefault("project_id", "")
        try:
            parsed = AuditEvent(**event)
        except TypeError as err:
            raise AuditError(f"Invalid tail event in audit archive {path}: {err}") from err
        if parsed.event_hash != self._compute_hash(
            parsed.sequence, parsed.timestamp, parsed.event_type, parsed.data,
            parsed.previous_hash, parsed.project_id, include_project_id=has_project_id,
        ):
            raise AuditError(f"Event hash mismatch in audit archive {path} tail.")
        return parsed.sequence + 1, parsed.event_hash

    def _append_to_disk(self, event: AuditEvent) -> None:
        """Append event to log file (raw, no retry).

        Args:
            event: Event to append
        """
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a") as f:
            event_dict = asdict(event)
            f.write(json.dumps(event_dict) + "\n")

    def _safe_append_to_disk(self, event: AuditEvent) -> None:
        """Append event to disk with retry-once, then raise AuditError.

        No in-memory buffer — if disk write fails after retry,
        the caller receives AuditError and decides whether to halt.
        """
        try:
            self._append_to_disk(event)
        except Exception:
            # Retry once after 100ms
            time.sleep(0.1)
            try:
                self._append_to_disk(event)
            except Exception as retry_err:
                raise AuditError(
                    f"Failed to persist audit event seq={event.sequence} "
                    f"type={event.event_type}: {retry_err}"
                ) from retry_err


def iter_audit_history(log_path: str | Path):
    """Stream events from ISO-week archives and the current log, oldest first.

    This standalone form avoids constructing :class:`AuditLog`, whose normal
    initialization loads the current log into memory.
    """
    log_path = Path(log_path)
    pattern = re.compile(re.escape(log_path.name) + r"\.(\d{4})-w(\d{2})(?:\.(\d+))?$")
    archives = []
    for path in log_path.parent.glob(log_path.name + ".*-w*"):
        match = pattern.fullmatch(path.name)
        if match:
            archives.append(((int(match[1]), int(match[2]), int(match[3] or 0), path.name), path))
    paths = [path for _, path in sorted(archives)] + [log_path]
    for path in paths:
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as stream:
            for line_no, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                    payload.setdefault("project_id", "")
                    yield AuditEvent(**payload)
                except (json.JSONDecodeError, TypeError) as err:
                    raise AuditError(f"Malformed event in {path} on line {line_no}: {err}") from err


# Singleton instance for global audit log
_global_audit_log = None
_audit_logs_by_path: dict[str, AuditLog] = {}


def reset_global_audit_log() -> None:
    """Reset the global audit log singleton (primarily for testing)."""
    global _global_audit_log, _audit_logs_by_path
    _global_audit_log = None
    _audit_logs_by_path = {}


def get_audit_log(log_path: Optional[str] = None, project_id: str = "") -> AuditLog:
    """Get global audit log instance.

    Args:
        log_path: Path to audit log file (defaults to ``.snodo/audit.log``
            resolved against the PROJECT ROOT, not the cwd — the audit log is
            an attestation that must survive an execution, and executing from a
            task worktree whose ``cwd`` is the worktree must not point the
            attestation at the worktree's throwaway copy (Fixes #73). It is a
            property of the PROJECT, not the user, so SNODO_HOME does not
            redirect it.)
            ``SNODO_AUDIT_LOG`` overrides the default for test isolation only.
        project_id: Optional project identifier
    """
    global _global_audit_log, _audit_logs_by_path
    if log_path is None or log_path == ".snodo/audit.log":
        override = os.environ.get("SNODO_AUDIT_LOG")
        if override:
            log_path = override
        else:
            log_path = _resolve_default_audit_path()

    # Coder subprocesses may run self-check commands in a task worktree. Keep
    # their audit activity process-local to a temporary log so neither the
    # governed project chain nor any worktree .snodo/ directory is mutated.
    # A stable path within this process preserves normal get/read history
    # behavior for callers that inspect the log after appending.
    if os.environ.get("SNODO_CODER_SUBPROCESS") == "1":
        original_path = Path(log_path).expanduser().resolve()
        if ".snodo" in original_path.parts:
            token = hashlib.sha256(str(original_path).encode("utf-8")).hexdigest()[:16]
            log_path = str(Path(tempfile.gettempdir()) / "snodo-coder-audit" / f"{os.getpid()}-{token}.log")

    resolved_path = str(Path(log_path).expanduser().resolve())
    resolved_project_id = project_id or _resolve_project_id_for_log(Path(resolved_path))
    audit_log = _audit_logs_by_path.get(resolved_path)
    if audit_log is None:
        audit_log = AuditLog(resolved_path, project_id=resolved_project_id)
        _audit_logs_by_path[resolved_path] = audit_log
    elif resolved_project_id and audit_log._project_id != resolved_project_id:
        audit_log._project_id = resolved_project_id

    _global_audit_log = audit_log
    return audit_log


def _resolve_project_id_for_log(log_path: Path) -> str:
    """Resolve an audit log's owning project before falling back to process root.

    A conventional ``<root>/.snodo/audit.log`` path carries its own project
    context, even when an MCP host's cwd is outside that project.
    """
    try:
        resolved_path = log_path.expanduser().resolve()
        if resolved_path.parent.name == ".snodo":
            from snodo.project import get_project_id

            project_id, _ = get_project_id(str(resolved_path.parent.parent))
            if project_id:
                return project_id
    except Exception as e:  # noqa: BLE001 — resolution failure must never break logging
        _logger.debug("Could not resolve project_id from audit log path: %s", e)
    return _resolve_default_project_id()


def _resolve_default_project_id() -> str:
    """Resolve the default project ID against the project root.

    Resolves canonical project identity (ADR 012) using get_project_id when
    inside a project directory. Falls back to empty string when not inside a
    project.
    """
    try:
        from snodo.paths import resolve_project_root
        root = resolve_project_root()
        if root:
            from snodo.project import get_project_id
            pid, _ = get_project_id(root)
            return pid or ""
    except Exception as e:  # noqa: BLE001 — resolution failure must never break the log default
        _logger.debug("Could not resolve default project_id for audit log: %s", e)
    return ""


def _resolve_default_audit_path() -> str:
    """Resolve the default ``.snodo/audit.log`` against the project root.

    The default path must name the PROJECT's audit chain even when the process
    runs from a task worktree (background jobs spawn the CLI with ``cwd`` set
    to the worktree, and the branch under judgement — plus the merge gate that
    reads its ``verification_executed`` history — lives in the project, not the
    worktree). ``resolve_project_root`` honors ``SNODO_PROJECT_ROOT`` (set by
    the job wrapper) and otherwise walks up from the cwd, so this resolves to
    the real project in both the inline and background paths. Falls back to a
    cwd-relative ``.snodo/audit.log`` when no project root is resolvable,
    preserving the historical behaviour outside a project tree.
    """
    try:
        from snodo.paths import resolve_project_root
        root = resolve_project_root()
        if root:
            return str(Path(root) / ".snodo" / "audit.log")
    except Exception as e:  # noqa: BLE001 — resolution failure must never break the log default
        _logger.debug("Could not resolve project root for the default audit log: %s", e)
    return ".snodo/audit.log"


def log_event(event_type: str, data: Dict[str, Any]) -> AuditEvent:
    """Log an event to the global audit log (convenience function).

    Args:
        event_type: Type of event
        data: Event data

    Returns:
        Created AuditEvent
    """
    return get_audit_log().append_event(event_type, data)
