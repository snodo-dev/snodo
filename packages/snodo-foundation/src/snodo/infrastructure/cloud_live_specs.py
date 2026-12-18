"""Best-effort content-addressed uploads for live task specifications."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import quote

import httpx

from snodo.infrastructure.paths import resolve_home

_logger = logging.getLogger(__name__)
MAX_SPEC_CHARACTERS = 20_000
_lock = threading.Lock()
_in_flight: set[str] = set()
_retry_at: dict[str, float] = {}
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
    if digest is None or is_uploaded(digest):
        return digest
    with _lock:
        if time.monotonic() < _retry_at.get(digest, 0.0):
            return digest
        if digest in _in_flight:
            return digest
        _in_flight.add(digest)
    thread = threading.Thread(
        target=_upload, args=(digest, spec, base_url, api_key), daemon=True,
    )
    thread.start()
    return digest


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
    path = _cache_path()
    key = str(path)
    try:
        stat = os.stat(path)
    except OSError:
        with _uploaded_cache_lock:
            _uploaded_cache.pop(key, None)
        return frozenset()
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _uploaded_cache_lock:
        cached = _uploaded_cache.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        hashes = data.get("hashes", [])
        result = frozenset(item for item in hashes if isinstance(item, str))
    except (OSError, ValueError, AttributeError, TypeError):
        result = frozenset()
    with _uploaded_cache_lock:
        _uploaded_cache[key] = (stamp, result)
    return result


def is_uploaded(digest: str) -> bool:
    snapshot = _snapshot_uploaded.get()
    if snapshot is not None:
        return digest in snapshot
    return digest in _load_uploaded_hashes()


def _mark_uploaded(digest: str) -> None:
    path = _cache_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        hashes = data.get("hashes", [])
    except (OSError, ValueError, AttributeError):
        hashes = []
    path.parent.mkdir(parents=True, exist_ok=True)
    hashes = [item for item in hashes if item != digest] + [digest]
    path.write_text(json.dumps({"hashes": hashes[-_CACHE_LIMIT:]}), encoding="utf-8")
    with _uploaded_cache_lock:
        _uploaded_cache.pop(str(path), None)


def _upload(digest: str, spec: str, base_url: str, api_key: str) -> None:
    url = f"{base_url.rstrip('/')}/v1/live/specs/{quote(digest, safe='')}"
    try:
        response = httpx.put(
            url, content=spec.encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "text/plain; charset=utf-8"},
            timeout=10.0,
        )
        if 200 <= response.status_code < 300 or response.status_code == 409:
            _mark_uploaded(digest)
        elif response.status_code == 429:
            delay = 1.0
            try:
                delay = max(0.0, float(response.json().get("retry_after", delay)))
            except (ValueError, TypeError, AttributeError):
                pass
            with _lock:
                _retry_at[digest] = time.monotonic() + delay
        else:
            _logger.warning("Live spec upload failed: %s -> HTTP %s", url, response.status_code)
    except Exception as exc:  # best effort; next snapshot retries
        _logger.warning("Live spec upload failed: %s -> %s", url, exc)
    finally:
        with _lock:
            _in_flight.discard(digest)
