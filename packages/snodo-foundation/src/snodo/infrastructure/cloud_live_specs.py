"""Best-effort content-addressed uploads for live task specifications."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from contextvars import ContextVar
from pathlib import Path

import httpx

from snodo.infrastructure.cloud_live_answers import (
    load_uploaded_hashes,
    save_uploaded_hash,
    schedule_live_upload,
    upload_live_content,
    wait_for_threads,
)
from snodo.infrastructure.paths import resolve_home

_logger = logging.getLogger(__name__)
MAX_SPEC_CHARACTERS = 20_000
_lock = threading.Lock()
_in_flight: set[str] = set()
_retry_at: dict[str, float] = {}
_threads: list[threading.Thread] = []
_CACHE_LIMIT = 5000
_suppression_lock = threading.Lock()
_suppression_scanned: dict[tuple[str, str], dict[str, tuple[int, int, int, int]]] = {}
_suppression_mocked: set[tuple[str, str]] = set()
# In-memory uploaded-hash cache keyed by path, validated by mtime_ns and size.
_uploaded_cache: dict[str, tuple[tuple[int, int], frozenset[str]]] = {}
_uploaded_cache_lock = threading.Lock()
_snapshot_uploaded: ContextVar[frozenset[str] | None] = ContextVar(
    "snodo_live_specs_snapshot_uploaded", default=None,
)


def spec_hash(spec: str) -> str | None:
    """Hash exact UTF-8 content, excluding specs beyond the cloud limit."""
    if len(spec) > MAX_SPEC_CHARACTERS:
        return None
    return hashlib.sha256(spec.encode("utf-8")).hexdigest()


def schedule_upload(spec: str, base_url: str, api_key: str) -> str | None:
    """Return its hash and upload off-thread unless it is already accepted."""
    digest = spec_hash(spec)
    if digest is None:
        return None
    return schedule_live_upload(
        digest=digest,
        text=spec,
        base_url=base_url,
        api_key=api_key,
        is_uploaded=is_uploaded,
        upload=_upload,
        lock=_lock,
        in_flight=_in_flight,
        retry_at=_retry_at,
        threads=_threads,
    )


def prepare_snapshot(snapshot: dict, root: str, base_url: str, api_key: str) -> dict:
    """Add hashes to task entries and queue bounded spec uploads."""
    from copy import deepcopy

    result = deepcopy(snapshot)
    root_path = Path(root)
    plan_specs = _plan_spec_index(root_path)
    token = _snapshot_uploaded.set(_load_uploaded_hashes())
    try:
        for task in _task_entries(result):
            spec = _read_spec(root_path, task["id"], plan_specs)
            if spec is None or len(spec) > MAX_SPEC_CHARACTERS:
                continue
            digest = schedule_upload(spec, base_url, api_key)
            if digest is not None:
                task["spec_hash"] = digest
    finally:
        _snapshot_uploaded.reset(token)
    return result


def delivery_suppressed(root: str, session_id: str, *, include_mock: bool = False) -> bool:
    """Honor the existing mock/benchmark delivery exclusion for spec bytes."""
    if os.environ.get("SNODO_BENCHMARK") == "1":
        return True
    if include_mock:
        return False

    audit_path = Path(root) / ".snodo" / "audit.log"
    session_key = (str(audit_path.resolve()), session_id)
    with _suppression_lock:
        if session_key in _suppression_mocked:
            return True

    try:
        archives = _archive_paths(audit_path)
        with _suppression_lock:
            scanned = _suppression_scanned.setdefault(session_key, {})
            pending = []
            for archive in archives:
                signature = _stat_signature(archive)
                if signature is None:
                    continue
                path_key = str(archive)
                if scanned.get(path_key) != signature:
                    pending.append((archive, path_key, signature))

        for archive, path_key, signature in pending:
            if _path_has_mock(archive, session_id):
                with _suppression_lock:
                    _suppression_mocked.add(session_key)
                return True
            with _suppression_lock:
                _suppression_scanned.setdefault(session_key, {})[path_key] = signature

        if audit_path.exists() and _path_has_mock(audit_path, session_id):
            with _suppression_lock:
                _suppression_mocked.add(session_key)
            return True
    except OSError:
        return False
    return False


def _archive_paths(audit_path: Path) -> list[Path]:
    pattern = re.compile(re.escape(audit_path.name) + r"\.(\d{4})-w(\d{2})(?:\.(\d+))?$")
    archives = []
    for path in audit_path.parent.glob(audit_path.name + ".*-w*"):
        match = pattern.fullmatch(path.name)
        if match:
            archives.append(((int(match[1]), int(match[2]), int(match[3] or 0), path.name), path))
    return [path for _, path in sorted(archives)]


def _stat_signature(path: Path) -> tuple[int, int, int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


def _path_has_mock(path: Path, session_id: str) -> bool:
    for event in _iter_audit_file(path):
        data = event.data or {}
        if data.get("session_id") != session_id:
            continue
        usage = data.get("usage", [])
        if data.get("coder") == "mock" or any(
            isinstance(item, dict) and item.get("coder") == "mock"
            for item in usage if isinstance(usage, list)
        ):
            return True
    return False


def _iter_audit_file(path: Path):
    from snodo.infrastructure.audit import AuditError, AuditEvent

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


def _task_entries(snapshot: dict):
    yield from snapshot.get("tasks", [])
    for plan in snapshot.get("plans", []):
        yield from plan.get("tasks", [])
        for wave in plan.get("waves", []):
            yield from wave.get("tasks", [])


def _plan_spec_index(root: Path) -> dict[str, Path]:
    """Index retained plan specs by task id in one walk of the plans tree."""
    plans = root / ".snodo" / "plans"
    if not plans.is_dir():
        return {}
    index: dict[str, Path] = {}
    for dirpath, _dirnames, filenames in os.walk(plans):
        for name in filenames:
            if not name.endswith("_task.md"):
                continue
            task_id = name[: -len("_task.md")]
            index.setdefault(task_id, Path(dirpath) / name)
    return index


def _read_spec(
    root: Path, task_id: str, plan_specs: dict[str, Path] | None = None,
) -> str | None:
    """Read known task-spec locations without ever putting text in liveness."""
    snodo = root / ".snodo"
    candidates = [
        snodo / "tasks" / task_id / name
        for name in ("task.md", "spec.md", "description.md", "task.json", "state.json")
    ]
    if plan_specs is None:
        plan_specs = _plan_spec_index(root)
    plan_spec = plan_specs.get(task_id)
    if plan_spec is not None:
        candidates.append(plan_spec)
    for path in candidates:
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                if path.suffix == ".json":
                    value = json.loads(text)
                    text = value.get("description") or value.get("spec") or ""
                return text if isinstance(text, str) else None
        except (OSError, ValueError, AttributeError):
            continue
    return None


def _cache_path() -> Path:
    return resolve_home() / "cloud_live_specs.json"


def _load_uploaded_hashes() -> frozenset[str]:
    return load_uploaded_hashes(_cache_path(), _uploaded_cache, _uploaded_cache_lock)


def is_uploaded(digest: str) -> bool:
    snapshot = _snapshot_uploaded.get()
    if snapshot is not None:
        return digest in snapshot
    return digest in _load_uploaded_hashes()


def _mark_uploaded(digest: str) -> None:
    save_uploaded_hash(_cache_path(), digest, _uploaded_cache, _uploaded_cache_lock)


def _upload(digest: str, spec: str, base_url: str, api_key: str) -> None:
    upload_live_content(
        digest=digest,
        text=spec,
        base_url=base_url,
        api_key=api_key,
        path="/v1/live/specs",
        label="Live spec",
        logger=_logger,
        mark_uploaded=_mark_uploaded,
        retry_at=_retry_at,
        lock=_lock,
        in_flight=_in_flight,
        upload=httpx.put,
    )


def wait_for_uploads(timeout: float = 3.0) -> None:
    """Wait at most *timeout* seconds for in-flight spec uploads."""
    wait_for_threads(_threads, _lock, timeout)
