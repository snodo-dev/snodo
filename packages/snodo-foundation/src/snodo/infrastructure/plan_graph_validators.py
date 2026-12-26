"""Validator facts for one plan-graph task, read from jobs and the protocol.

The module mirrors the read-only rules the local dashboard uses: validator
models come from the newest task job's recorded usage entries, selector
decisions come from the task job's log or the inline segment of a queue run
log, and categories come from the project protocol. Every read is bounded and
a missing or malformed file degrades to an empty value instead of raising.
"""

from __future__ import annotations

import heapq
import json
import math
import re
from pathlib import Path

import yaml

#: Maximum bytes read from the tail of a task job log.
MAX_LOG_BYTES = 200 * 1024
#: Maximum number of newest job folders whose metadata is examined.
MAX_JOBS = 5000
#: Maximum bytes read from the head of a queue run log.
RUN_LOG_BYTES = 8 * 1024 * 1024
#: Maximum number of newest queue-run job logs inspected for inline tickets.
RUN_CANDIDATES = 50

_HEADER_LINES = 20
_MAX_STATE_BYTES = 16 * 1024 * 1024
_MAX_METADATA_BYTES = 128 * 1024
_MAX_PROTOCOL_BYTES = 1024 * 1024

_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}\Z")
_SELECTED = re.compile(
    r"^\s+(?P<id>[^:]+): model selected (?P<model>\S+) "
    r"\(decided_by=(?P<decided_by>[^,)]*)"
    r"(?:, sampled=[^,)]*)?"
    r"(?:, p=(?P<probability>[0-9]+(?:\.[0-9]+)?))?"
    r"(?:, runner_up=\S+ \(p=[0-9]+(?:\.[0-9]+)?\))?\)$"
)
_TICKET = re.compile(r"^  \[(?P<id>[^\]]+)\] (?P<text>.*)$")


def _safe_name(value) -> bool:
    return (
        isinstance(value, str)
        and ".." not in value
        and _NAME_PATTERN.fullmatch(value) is not None
    )


def _inside(path: Path, root: Path) -> Path | None:
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return resolved if resolved.is_relative_to(root) else None


def _job_dirs(jobs_root: Path) -> list[Path]:
    def entries():
        try:
            iterator = jobs_root.iterdir()
        except (OSError, RuntimeError):
            return
        for entry in iterator:
            resolved = _inside(entry, jobs_root)
            if resolved is None:
                continue
            try:
                if not resolved.is_dir():
                    continue
                mtime = entry.stat().st_mtime_ns
            except OSError:
                continue
            yield (mtime, entry.name, resolved)

    try:
        return [entry[2] for entry in heapq.nlargest(MAX_JOBS, entries())]
    except (OSError, RuntimeError, TypeError, ValueError):
        return []


def _metadata(job: Path, jobs_root: Path) -> dict:
    path = _inside(job / "task.json", jobs_root)
    if path is None:
        return {}
    try:
        if not path.is_file():
            return {}
        with path.open("rb") as stream:
            raw = stream.read(_MAX_METADATA_BYTES)
        value = json.loads(raw)
    except (OSError, ValueError, UnicodeError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _models_from_job(job: Path, jobs_root: Path) -> dict:
    path = _inside(job / "state.json", jobs_root)
    if path is None:
        return {}
    try:
        if not path.is_file() or path.stat().st_size > _MAX_STATE_BYTES:
            return {}
        with path.open("rb") as stream:
            state = json.loads(stream.read(_MAX_STATE_BYTES))
    except (OSError, ValueError, UnicodeError, TypeError, RecursionError):
        return {}
    usage = state.get("usage") if isinstance(state, dict) else None
    if not isinstance(usage, list):
        return {}
    latest: dict[str, tuple[tuple[int, object], str]] = {}
    for entry in usage:
        if not isinstance(entry, dict):
            continue
        role = entry.get("role")
        if not isinstance(role, str) or not role.startswith("validator:") or not role[10:]:
            continue
        model = entry.get("served_model")
        if not isinstance(model, str) or not model:
            model = entry.get("model")
        if not isinstance(model, str) or not model:
            continue
        timestamp = entry.get("timestamp")
        # Numeric timestamps take precedence over strings in mixed histories.
        if isinstance(timestamp, str):
            key: tuple[int, object] = (0, timestamp)
        elif isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
            if isinstance(timestamp, float) and not math.isfinite(timestamp):
                continue
            key = (1, timestamp)
        else:
            continue
        validator = role[10:]
        if validator not in latest or key >= latest[validator][0]:
            latest[validator] = (key, model)
    return {validator: value[1] for validator, value in latest.items()}


def _protocol_categories(root: Path) -> dict:
    path = _inside(root / "protocol.yml", root)
    if path is None:
        return {}
    try:
        if not path.is_file():
            return {}
        with path.open("rb") as stream:
            raw = stream.read(_MAX_PROTOCOL_BYTES + 1)
        if len(raw) > _MAX_PROTOCOL_BYTES:
            return {}
        data = yaml.safe_load(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError, yaml.YAMLError, RecursionError):
        return {}
    entries = data.get("validators") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return {}
    categories = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        validator_id = entry.get("validator_id")
        validator_type = entry.get("validator_type")
        if isinstance(validator_id, str) and isinstance(validator_type, str):
            categories[validator_id] = validator_type
    return categories


def _log_path(job: Path, jobs_root: Path) -> Path | None:
    path = _inside(job / "stdout.log", jobs_root)
    try:
        if path is None or not path.is_file():
            return None
        return path
    except OSError:
        return None


def _tail_text(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - MAX_LOG_BYTES))
            raw = stream.read(MAX_LOG_BYTES)
        return raw.decode("utf-8", errors="replace")
    except (OSError, UnicodeError):
        return None


def _parse_selected(line: str):
    match = _SELECTED.fullmatch(line)
    if not match:
        return None
    probability = match.group("probability")
    try:
        value = float(probability) if probability is not None else None
    except ValueError:
        value = None
    return match.group("id"), {
        "model": match.group("model"),
        "decided_by": match.group("decided_by") or None,
        "probability": value,
    }


def _ticket_selection(text: str) -> dict:
    result = {}
    for line in text.splitlines():
        parsed = _parse_selected(line)
        if parsed is None:
            continue
        validator_id, choice = parsed
        result[validator_id] = choice
    return result


def _inline_selection(text: str, plan_name: str) -> dict:
    if not isinstance(text, str) or not isinstance(plan_name, str):
        return {}
    header = "Plan: " + plan_name
    found = False
    result = {}
    ticket = None
    selected = None
    for number, line in enumerate(text.splitlines()):
        if number < _HEADER_LINES and line == header:
            found = True
        marker = _TICKET.match(line)
        if marker:
            if ticket is not None:
                result[ticket] = selected
                ticket = None
                selected = None
            if marker.group("text").strip() == "executing...":
                ticket = marker.group("id")
                selected = {}
            continue
        if line.startswith("Wave "):
            if ticket is not None:
                result[ticket] = selected
                ticket = None
                selected = None
            continue
        if ticket is not None:
            parsed = _parse_selected(line)
            if parsed is not None:
                validator_id, choice = parsed
                selected[validator_id] = choice
    if ticket is not None:
        result[ticket] = selected
    return result if found else {}


def _run_log(job: Path, jobs_root: Path, plan_name: str, not_after=None):
    path = _log_path(job, jobs_root)
    if path is None:
        return None
    try:
        mtime = path.stat().st_mtime_ns
        if not_after is not None and mtime <= not_after:
            return None
        header = ("Plan: " + plan_name).encode("utf-8")
        with path.open("rb") as stream:
            found = False
            for _ in range(_HEADER_LINES):
                line = stream.readline()
                if not line:
                    break
                if line.rstrip(b"\r\n") == header:
                    found = True
                    break
            if not found:
                return None
            stream.seek(0)
            data = stream.read(RUN_LOG_BYTES)
        return {"mtime": mtime, "text": data.decode("utf-8", errors="replace")}
    except (OSError, UnicodeError):
        return None


def _run_candidate(meta: dict) -> bool:
    if meta.get("task_plan"):
        return False
    return bool(meta.get("queue_run") or meta.get("plan_name") or meta.get("plan"))


def validators_for_task(project_root, plan_name, task_ref):
    """Return ``(job_id, validators)`` for *task_ref* in *plan_name*.

    ``job_id`` is the newest task job for the ticket, or ``None``. Each
    validator entry carries its protocol category, selected model, selector,
    probability and a null outcome (supplied by the delivery layer). Missing,
    unsafe or malformed inputs produce empty values and never raise.
    """
    try:
        if not _safe_name(plan_name) or not _safe_name(task_ref):
            return None, []
        project = Path(project_root)
        root = (project / ".snodo").resolve(strict=True)
        jobs_root = _inside(root / "jobs", root)
        if jobs_root is None or not jobs_root.is_dir():
            return None, []
        jobs = _job_dirs(jobs_root)
        ticket_job = None
        job_id = None
        models = {}
        models_found = False
        run_jobs: list[Path] = []
        for job in jobs:
            meta = _metadata(job, jobs_root)
            matches_task = (
                meta.get("task_id") == task_ref
                and meta.get("task_plan") == plan_name
            )
            if ticket_job is None and matches_task:
                ticket_job = job
                job_id = job.name
            if ticket_job is not None and not models_found and matches_task:
                candidate = _models_from_job(job, jobs_root)
                if candidate:
                    models = candidate
                    models_found = True
            if len(run_jobs) < RUN_CANDIDATES and _run_candidate(meta):
                run_jobs.append(job)
            if models_found and len(run_jobs) >= RUN_CANDIDATES and ticket_job is not None:
                break

        selection = {}
        best_time = None
        if ticket_job is not None:
            try:
                job_time = ticket_job.stat().st_mtime_ns
            except OSError:
                job_time = -1
            path = _log_path(ticket_job, jobs_root)
            log_time = None
            if path is not None:
                try:
                    log_time = path.stat().st_mtime_ns
                except OSError:
                    log_time = None
            best_time = log_time if log_time is not None else job_time
            if path is not None:
                text = _tail_text(path)
                if text:
                    selection = _ticket_selection(text)

        for job in run_jobs:
            try:
                log = _run_log(job, jobs_root, plan_name, not_after=best_time)
                if log is None:
                    continue
                selected = _inline_selection(log["text"], plan_name)
                if not isinstance(selected, dict):
                    continue
                records = selected.get(task_ref)
                if not isinstance(records, dict):
                    continue
                if best_time is None or log["mtime"] > best_time:
                    selection = records
                    best_time = log["mtime"]
            except Exception:
                continue

        categories = _protocol_categories(root)
        validators = []
        for validator_id in sorted(set(models) | set(selection)):
            choice = selection.get(validator_id)
            if not isinstance(choice, dict):
                choice = {}
            model = models.get(validator_id)
            if not isinstance(model, str) or not model:
                selected_model = choice.get("model")
                model = selected_model if isinstance(selected_model, str) and selected_model else None
            decided_by = choice.get("decided_by")
            if not isinstance(decided_by, str) or not decided_by:
                decided_by = None
            probability = choice.get("probability")
            if (
                isinstance(probability, bool)
                or not isinstance(probability, (int, float))
                or (isinstance(probability, float) and not math.isfinite(probability))
            ):
                probability = None
            else:
                probability = float(probability)
            validators.append({
                "id": validator_id,
                "category": categories.get(validator_id),
                "model": model,
                "decided_by": decided_by,
                "probability": probability,
                "outcome": None,
            })
        return job_id, validators
    except Exception:
        return None, []
