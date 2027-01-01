"""In-flight model call store: one ``inflight.json`` per job folder.

Records only short fields (role, model, task_ref) and a numeric start time,
never prompts, messages or log text. Failures are swallowed at debug level.
"""

import json
import logging
import math
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from snodo.infrastructure.state import atomic_update_json

_logger = logging.getLogger(__name__)

FILENAME = "inflight.json"
MAX_AGE_SECONDS = 2 * 60 * 60
_LIMITS = {"role": 64, "model": 128, "task_ref": 128}
_JOB_ID = re.compile(r"[A-Za-z0-9_.-]+\Z")
_CALL_LOCK = threading.RLock()
_ENDED: dict[tuple[str, str], float] = {}

def _job_key(job_dir) -> str:
    try:
        return os.path.abspath(os.fspath(job_dir))
    except Exception:
        return str(job_dir)

def _prune_ended(now: float) -> None:
    cutoff = now - MAX_AGE_SECONDS
    for tombstone, ended_at in list(_ENDED.items()):
        if ended_at < cutoff:
            _ENDED.pop(tombstone, None)

def _clean(value, limit):
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable()).strip()[:limit]

def _timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None

def _entry(call_id, raw, now):
    if not isinstance(call_id, str) or not call_id or not isinstance(raw, dict):
        return None
    started_at = _timestamp(raw.get("started_at"))
    if started_at is None or now - started_at > MAX_AGE_SECONDS:
        return None
    if any(not isinstance(raw.get(key), str) for key in _LIMITS):
        return None
    return {
        "role": _clean(raw["role"], _LIMITS["role"]),
        "model": _clean(raw["model"], _LIMITS["model"]),
        "task_ref": _clean(raw["task_ref"], _LIMITS["task_ref"]),
        "started_at": started_at,
    }

def job_dir_for(job_id: str) -> Path | None:
    try:
        if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id) or ".." in job_id:
            return None
        root = os.environ.get("SNODO_PROJECT_ROOT")
        if not root:
            return None
        from snodo.project import _is_system_root_or_temp
        if _is_system_root_or_temp(root):
            return None
        jobs_dir = Path(root) / ".snodo" / "jobs"
        job_dir = jobs_dir / job_id
        if not job_dir.is_dir() or job_dir.resolve().parent != jobs_dir.resolve():
            return None
        return job_dir
    except Exception as e:
        _logger.debug("Failed to resolve job dir for %r: %s", job_id, e)
        return None

def task_dir_for(task_ref: str) -> Path | None:
    """Resolve the existing task state folder that owns *task_ref*.

    A foreground run has no job folder; its calls live with the ticket under
    ``.snodo/tasks``. A recovery round resolves to the ticket state that
    already exists, and no folder is created for an unknown id.
    """
    try:
        if not isinstance(task_ref, str) or not task_ref:
            return None
        root = os.environ.get("SNODO_PROJECT_ROOT")
        if not root:
            return None
        from snodo.project import _is_system_root_or_temp
        if _is_system_root_or_temp(root):
            return None
        from snodo.infrastructure.cloud_usage import resolve_task_state_ref
        state_ref = resolve_task_state_ref(root, task_ref, allow_create=False)
        if not state_ref:
            return None
        tasks_dir = Path(root) / ".snodo" / "tasks"
        task_dir = tasks_dir / state_ref
        if not task_dir.is_dir() or task_dir.resolve().parent != tasks_dir.resolve():
            return None
        return task_dir
    except Exception as e:
        _logger.debug("Failed to resolve task dir for %r: %s", task_ref, e)
        return None


def begin_call(job_dir, call_id, role, model, task_ref) -> None:
    with _CALL_LOCK:
        try:
            key = _clean(call_id, 128)
            if not key:
                return
            job_key = _job_key(job_dir)
            if (job_key, key) in _ENDED:
                _prune_ended(time.time())
                if (job_key, key) in _ENDED:
                    return

            def _update(data: dict) -> None:
                now = time.time()
                kept = {}
                for cid, raw in data.items():
                    entry = _entry(cid, raw, now)
                    if entry is not None:
                        kept[cid] = entry
                kept[key] = {
                    "role": _clean(role, _LIMITS["role"]),
                    "model": _clean(model, _LIMITS["model"]),
                    "task_ref": _clean(task_ref, _LIMITS["task_ref"]),
                    "started_at": now,
                }
                data.clear()
                data.update(kept)

            atomic_update_json(Path(job_dir), FILENAME, _update)
        except Exception as e:
            _logger.debug("Failed to begin inflight call in %r: %s", job_dir, e)

def end_call(job_dir, call_id) -> None:
    with _CALL_LOCK:
        try:
            key = _clean(call_id, 128)
            if not key:
                return
            now = time.time()
            _prune_ended(now)
            _ENDED[(_job_key(job_dir), key)] = now

            def _update(data: dict) -> None:
                data.pop(key, None)

            atomic_update_json(Path(job_dir), FILENAME, _update)
        except Exception as e:
            _logger.debug("Failed to end inflight call in %r: %s", job_dir, e)

def _load(job_dir):
    try:
        raw = json.loads((Path(job_dir) / FILENAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}

def read_calls(job_dir, now=None) -> list[dict]:
    try:
        current = _timestamp(now) if now is not None else time.time()
        if current is None:
            current = time.time()
        rows = []
        for call_id, raw in _load(job_dir).items():
            entry = _entry(call_id, raw, current)
            if entry is not None:
                rows.append((entry["started_at"], call_id, entry))
        rows.sort(key=lambda row: (row[0], row[1]))
        return [
            {
                "id": call_id, "role": entry["role"], "model": entry["model"],
                "task_ref": entry["task_ref"],
                "started_at": datetime.fromtimestamp(entry["started_at"], timezone.utc).isoformat(),
            }
            for _, call_id, entry in rows
        ]
    except Exception as e:
        _logger.debug("Failed to read inflight calls in %r: %s", job_dir, e)
        return []

@contextmanager
def track_call(job_dir, role, model, task_ref):
    call_id = uuid.uuid4().hex
    begin_call(job_dir, call_id, role, model, task_ref)
    try:
        yield call_id
    finally:
        end_call(job_dir, call_id)
