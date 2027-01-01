"""A record of each review, kept outside the repository in the snodo home.
FILE: snodo/infrastructure/review_runs.py
Each record is one small, owner-only JSON file in ``<resolve_home()>/reviews``.
It carries only identity, change references, model progress, timing and outcome
counts; never the question, diff, file name, title, finding, error or key.
Failures to write or read a record never stop or slow a review.
"""
from __future__ import annotations
import json
import logging
import os
import secrets
import tempfile
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NotRequired, TypedDict
from snodo import paths as _paths
from snodo.infrastructure import run_liveness
from snodo.infrastructure.run_liveness import pid_alive
_logger = logging.getLogger(__name__)
REVIEW_ID_PREFIX, REVIEWS_DIRNAME, REVIEWS_DIR = "review_", "reviews", "reviews"
MAX_AGE_DAYS, RETENTION_DAYS, MAX_RECORDS, MAX_REVIEW_RECORDS = 7, 7, 200, 200
MAX_MODEL_NAME_CHARS = 200
STATUS_RUNNING, STATUS_COMPLETE, STATUS_FAILED = "running", "complete", "failed"
_STATUSES = frozenset({STATUS_RUNNING, STATUS_COMPLETE, STATUS_FAILED})
_FAILED_WORDS = frozenset({"failed", "fail", "failure", "error", "errored"})
_COMPLETE_WORDS = frozenset({"complete", "completed", "success", "succeeded", "done", "ok"})
_ORIGINAL_RESOLVE_HOME = _paths.resolve_home
_ORIGINAL_PID_ALIVE = pid_alive
resolve_home = _ORIGINAL_RESOLVE_HOME
ModelRecord = TypedDict("ModelRecord", {
    "model": str, "steps": int, "answered": bool,
    "input_tokens": NotRequired[int], "output_tokens": NotRequired[int],
})
ReviewRecord = TypedDict("ReviewRecord", {
    "id": str, "project": str, "base": NotRequired[str], "head": NotRequired[str],
    "pull_request": NotRequired[int | str], "title": NotRequired[str], "models": list[ModelRecord],
    "pid": int | None, "started_at": str, "ended_at": NotRequired[str],
    "ci": bool, "status": str, "findings": NotRequired[int],
})
def _home() -> Path:
    probe = resolve_home
    return Path(probe()) if probe is not _ORIGINAL_RESOLVE_HOME else Path(_paths.resolve_home())
def reviews_dir() -> Path:
    return _home() / REVIEWS_DIRNAME
def _probe_pid(pid: int, probe: Callable[[int], bool | None] | None = None) -> bool | None:
    if probe is not None:
        return probe(pid)
    current = pid_alive
    return current(pid) if current is not _ORIGINAL_PID_ALIVE else run_liveness.pid_alive(pid)
def _parse_time(value: Any) -> datetime | None:
    try:
        if isinstance(value, datetime):
            moment = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            moment = datetime.fromtimestamp(float(value), UTC)
        elif isinstance(value, str) and value.strip():
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        else:
            return None
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)
def _timestamp(value: Any = None) -> str:
    parsed = _parse_time(value)
    return (parsed if parsed is not None else datetime.now(UTC)).isoformat()
def _clean(value: Any, limit: int = MAX_MODEL_NAME_CHARS) -> str:
    return "".join(c for c in value if c.isprintable()).strip()[:limit] if isinstance(value, str) else ""
def _as_count(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0
def _as_bool(value: Any) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"} if isinstance(value, str) else bool(value)
def _short_commit(value: Any) -> str | None:
    text = _clean(value, 64).strip() if isinstance(value, str) else ""
    return text[:7] if text else None
def _resolved(project: Any) -> str:
    if project is None:
        return ""
    try:
        return str(Path(os.fspath(project)).expanduser().resolve())
    except (TypeError, ValueError, OSError, RuntimeError):
        return str(project)
def _normalize_pull_request(value: Any) -> int | str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        return int(text) if text.isdigit() else _clean(text, 40)
    return None
def _model_entry(entry: Any, *, final: bool) -> ModelRecord | None:
    item = {"model": entry} if isinstance(entry, str) else entry
    if not isinstance(item, Mapping):
        return None
    name = _clean(item.get("model"))
    if not name:
        return None
    result: ModelRecord = {
        "model": name, "steps": _as_count(item.get("steps")),
        "answered": _as_bool(item.get("answered")),
    }
    input_value, output_value = item.get("input_tokens"), item.get("output_tokens")
    if final or input_value is not None:
        result["input_tokens"] = _as_count(input_value)
    if final or output_value is not None:
        result["output_tokens"] = _as_count(output_value)
    return result
def _models_from(value: Any, *, final: bool) -> list[ModelRecord] | None:
    if value is None:
        return None
    items = [value] if isinstance(value, (str, Mapping)) else value
    try:
        items = items if isinstance(items, list) else list(items)
    except TypeError:
        return []
    return [model for item in items if (model := _model_entry(item, final=final)) is not None]
def _new_id(directory: Path) -> str:
    while True:
        candidate = REVIEW_ID_PREFIX + secrets.token_hex(6)
        if not (directory / f"{candidate}.json").exists():
            return candidate
def _write_record(path: Path, record: Mapping[str, Any]) -> None:
    directory = path.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(directory, 0o700)
    fd, temporary = tempfile.mkstemp(dir=str(directory), prefix=f".{path.name}-", suffix=".tmp")
    try:
        with suppress(OSError):
            os.chmod(temporary, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(record), handle, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
        with suppress(OSError):
            os.chmod(path, 0o600)
    except Exception:
        with suppress(OSError):
            os.unlink(temporary)
        raise
def _read_raw(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None
def _coerce_record(raw: Mapping[str, Any]) -> ReviewRecord | None:
    review_id, project, status = raw.get("id"), raw.get("project"), raw.get("status")
    if not isinstance(review_id, str) or not review_id.startswith(REVIEW_ID_PREFIX):
        return None
    if "/" in review_id or "\\" in review_id or review_id in {".", ".."}:
        return None
    if not isinstance(project, str) or not project or status not in _STATUSES:
        return None
    pid, started = raw.get("pid"), raw.get("started_at")
    started_time = _parse_time(started)
    record: ReviewRecord = {
        "id": review_id, "project": project,
        "models": _models_from(raw.get("models"), final=False) or [],
        "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
        "started_at": _timestamp(started_time) if started_time is not None else str(started or ""),
        "ci": _as_bool(raw.get("ci")) if raw.get("ci") is not None else False,
        "status": status,
    }
    extras = {
        "base": _short_commit(raw.get("base")), "head": _short_commit(raw.get("head")),
        "pull_request": _normalize_pull_request(raw.get("pull_request")),
        "title": _clean(raw.get("title")) or None,
    }
    record.update({key: value for key, value in extras.items() if value is not None})
    ended = raw.get("ended_at")
    if ended is not None:
        ended_time = _parse_time(ended)
        record["ended_at"] = _timestamp(ended_time) if ended_time is not None else str(ended)
    findings = raw.get("findings")
    if findings is not None:
        record["findings"] = _as_count(findings)
    return record
def _prune(directory: Path, now: datetime, *, keep: int) -> None:
    try:
        entries = sorted(directory.glob("*.json"))
    except OSError:
        return
    cutoff, survivors = now - timedelta(days=MAX_AGE_DAYS), []
    for path in entries:
        raw = _read_raw(path)
        if raw is None:
            continue
        ended = _parse_time(raw.get("ended_at"))
        if ended is not None and ended < cutoff:
            with suppress(OSError):
                path.unlink()
            continue
        started = _parse_time(raw.get("started_at"))
        order = started or ended or datetime.min.replace(tzinfo=UTC)
        survivors.append((order, str(raw.get("id") or path.stem), path))
    survivors.sort(key=lambda item: (item[0], item[1]))
    for _, _, path in survivors[: max(0, len(survivors) - keep)]:
        with suppress(OSError):
            path.unlink()
def _path_for_id(review_id: str) -> Path:
    return reviews_dir() / f"{review_id}.json"
def _valid_id(review_id: Any) -> bool:
    return isinstance(review_id, str) and review_id.startswith(REVIEW_ID_PREFIX)
def start_review_run(project_root: str | Path | None = None, *, base: str | None = None, head: str | None = None, pull_request: int | str | None = None, models: Iterable[Any] | None = None, now: datetime | float | str | None = None, pid: int | None = None, ci: bool | None = None, change: Any = None, review_id: str | None = None) -> ReviewRecord:
    """Write a running review record and return it; never raise to the caller."""
    title = None
    try:
        if change is not None:
            get = change.get if isinstance(change, Mapping) else (lambda name: getattr(change, name, None))
            base = base if base is not None else get("base") or get("base_commit")
            head = head if head is not None else get("head") or get("head_commit")
            pull_request = pull_request if pull_request is not None else get("pull_request") or get("number")
            title = get("title")
        directory = reviews_dir()
        if not _valid_id(review_id):
            review_id = _new_id(directory)
        moment = _parse_time(now)
        if moment is None:
            moment = datetime.now(UTC)
        record: ReviewRecord = {
            "id": review_id, "project": _resolved(project_root),
            "models": _models_from(models, final=False) or [],
            "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else os.getpid(),
            "started_at": _timestamp(moment),
            "ci": _as_bool("CI" in os.environ if ci is None else ci),
            "status": STATUS_RUNNING,
        }
        extras = {
            "base": _short_commit(base), "head": _short_commit(head),
            "pull_request": _normalize_pull_request(pull_request),
            "title": _clean(title) or None,
        }
        record.update({key: value for key, value in extras.items() if value is not None})
        try:
            _prune(directory, moment, keep=max(0, MAX_RECORDS - 1))
            _write_record(directory / f"{review_id}.json", record)
        except Exception as exc:  # noqa: BLE001 - a record never stops a review
            _logger.debug("review run record not written: %s", exc)
        return record
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run record not started: %s", exc)
        return {
            "id": REVIEW_ID_PREFIX + secrets.token_hex(6), "project": _resolved(project_root),
            "models": [], "pid": os.getpid(), "started_at": _timestamp(None),
            "ci": "CI" in os.environ, "status": STATUS_RUNNING,
        }
def update_review_run(review_id: str, *, models: Iterable[Any] | None = None, status: str | None = None, findings: int | None = None, now: datetime | float | str | None = None) -> ReviewRecord | None:
    """Update the bounded model progress of a running record; never raise."""
    try:
        if not _valid_id(review_id):
            return None
        path = _path_for_id(review_id)
        raw = _read_raw(path)
        if raw is None:
            return None
        record = _coerce_record(raw)
        if record is None:
            return None
        if models is not None:
            normalized = _models_from(models, final=False)
            if normalized is not None:
                record["models"] = normalized
        if status is not None:
            lowered = str(status).strip().lower()
            if lowered in _FAILED_WORDS:
                record["status"] = STATUS_FAILED
            elif lowered in _COMPLETE_WORDS or lowered == STATUS_RUNNING:
                record["status"] = STATUS_RUNNING if lowered == STATUS_RUNNING else STATUS_COMPLETE
            if record["status"] != STATUS_RUNNING and "ended_at" not in record:
                record["ended_at"] = _timestamp(now)
        if findings is not None:
            record["findings"] = _as_count(findings)
        _write_record(path, record)
        return record
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run record not updated: %s", exc)
        return None
def finish_review_run(review_id: str, *, status: str | None = None, findings: int | None = None, models: Iterable[Any] | None = None, now: datetime | float | str | None = None, failed: bool = False) -> ReviewRecord | None:
    """Mark a review record complete or failed with its findings count; never raise."""
    try:
        if not _valid_id(review_id):
            return None
        path = _path_for_id(review_id)
        raw = _read_raw(path)
        existing = _coerce_record(raw) if raw is not None else None
        record: ReviewRecord = existing if existing is not None else {
            "id": review_id, "project": "", "models": [], "pid": None,
            "started_at": "", "ci": False, "status": STATUS_RUNNING,
        }
        normalized = _models_from(models, final=True)
        record["models"] = normalized if normalized is not None else (_models_from(record["models"], final=True) or [])
        if status is None:
            final_status = STATUS_FAILED if failed else STATUS_COMPLETE
        else:
            final_status = STATUS_FAILED if str(status).strip().lower() in _FAILED_WORDS else STATUS_COMPLETE
        record["status"] = final_status
        record["ended_at"] = _timestamp(now)
        record["findings"] = _as_count(findings if findings is not None else record.get("findings"))
        _write_record(path, record)
        return record
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run record not finished: %s", exc)
        return None
def list_review_runs(project_root: str | Path | None = None, *, pid_alive: Callable[[int], bool | None] | None = None) -> list[ReviewRecord]:
    """Return one repository's records, newest first; dead running ones are omitted."""
    try:
        project_path = _resolved(project_root)
        directory = reviews_dir() if project_path else None
        if directory is None or not directory.is_dir():
            return []
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name)
        except OSError:
            return []
        rows: list[tuple[float, str, ReviewRecord]] = []
        for entry in entries:
            if not entry.name.endswith(".json") or entry.name.startswith("."):
                continue
            try:
                if not entry.is_file():
                    continue
            except OSError:
                continue
            raw = _read_raw(entry)
            record = _coerce_record(raw) if raw is not None else None
            if record is None or _resolved(record["project"]) != project_path:
                continue
            if record["status"] == STATUS_RUNNING:
                pid = record.get("pid")
                if pid is not None and _probe_pid(pid, pid_alive) is False:
                    continue
            started = _parse_time(record.get("started_at"))
            rows.append((started.timestamp() if started is not None else 0.0, record["id"], record))
        rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return [row[2] for row in rows]
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run records not read: %s", exc)
        return []
def running_review_runs(project_root: str | Path | None = None, *, pid_alive: Callable[[int], bool | None] | None = None) -> list[ReviewRecord]:
    """Return the live running records of one repository, newest first."""
    return [record for record in list_review_runs(project_root, pid_alive=pid_alive) if record["status"] == STATUS_RUNNING]
