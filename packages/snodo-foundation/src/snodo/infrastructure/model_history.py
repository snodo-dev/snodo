"""Read per-model recon statistics from the append-only audit history."""

from __future__ import annotations

import json
import math
import statistics
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

from snodo.infrastructure.atomic_json import atomic_write_json
from snodo.infrastructure.model_catalog import lookup
from snodo.infrastructure.model_scorer import ModelStats

_JOB_CACHE_FILE = "model_history_cache.json"
_JOB_CACHE_SCHEMA = 3
_UsageEntry = tuple[str, str, bool | None, Any, Any, Any, tuple[str | None, ...], float | None]


@dataclass(frozen=True)
class RecentModelStats:
    """Recent validator call measurements for one model."""

    model: str
    calls: int
    avg_seconds: float | None
    avg_output_tokens: float | None
    errors: int
    error_rate: float
    checks: int = 0
    avg_check_seconds: float | None = None
    avg_calls_per_check: float | None = None
    avg_check_output_tokens: float | None = None

# In-process extracted job usage keyed by state file path and validated by
# (mtime_ns, size). Finished jobs never change, so repeated validator/coder
# history reads in one process only parse new or modified job state files.
_job_cache: dict[str, tuple[tuple[int, int], tuple[_UsageEntry, ...]]] = {}
_job_cache_lock = threading.Lock()


def _audit_events(log_path: Path) -> Iterable[dict[str, Any]]:
    """Stream decodable audit event objects from current and weekly logs."""
    archives = sorted(log_path.parent.glob(log_path.name + ".*-w*"), key=lambda p: p.name)
    for path in [*archives, log_path]:
        if not path.is_file():
            continue
        try:
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(event, dict):
                        yield event
        except OSError:
            continue


def _model_rates(model: str) -> tuple[float, float, int] | None:
    """Return (input rate, output rate, divisor) from the catalog, or None."""
    try:
        pricing = lookup(model)
        input_cost, output_cost = pricing.get("input_cost"), pricing.get("output_cost")
        if input_cost in (None, "unknown") or output_cost in (None, "unknown"):
            return None
        unit = pricing.get("cost_unit")
        divisor = 1_000_000 if unit == "per_1m" else 1 if unit == "per_token" else None
        if divisor is None:
            return None
        return float(input_cost), float(output_cost), divisor
    except (TypeError, ValueError, OverflowError):
        return None


def _cost_from_rates(
    rates: tuple[float, float, int] | None, input_tokens: int | float, output_tokens: int | float
) -> float | None:
    if rates is None:
        return None
    try:
        return (rates[0] * input_tokens + rates[1] * output_tokens) / rates[2]
    except (TypeError, ValueError, OverflowError):
        return None


def _model_cost_usd(model: str, input_tokens: int | float, output_tokens: int | float) -> float | None:
    """Price a call using catalog input/output rates and their declared unit."""
    return _cost_from_rates(_model_rates(model), input_tokens, output_tokens)


def _valid_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _parse_timestamp(value: Any) -> float | None:
    """Return an epoch-seconds timestamp, or None when the value is unusable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    try:
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _extract_job_usage(state: Any) -> tuple[_UsageEntry, ...]:
    """Extract the validator/coder usage records relevant to model history."""
    if not isinstance(state, dict) or not isinstance(state.get("usage"), list):
        return ()
    entries: list[_UsageEntry] = []
    for item in state["usage"]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if not isinstance(role, str) or not (role == "coder" or role.startswith("validator:")):
            continue
        model = item.get("model") or item.get("served_model")
        if not isinstance(model, str) or not model:
            continue
        duration = item.get("duration_ms")
        inp, out = item.get("input_tokens"), item.get("output_tokens")
        if not _valid_number(duration) or duration < 0:
            duration = None
        if not _valid_number(inp) or inp < 0:
            inp = None
        if not _valid_number(out) or out < 0:
            out = None
        success = item.get("outcome") == "success" if role.startswith("validator:") else None
        timestamp = _parse_timestamp(item.get("timestamp"))
        identifiers = tuple(
            str(value) if isinstance(value, (str, int)) and not isinstance(value, bool)
            and str(value) not in ("", "unknown") else None
            for value in (item.get(key) for key in ("task_id", "check_id", "repair_round", "attempt"))
        )
        entries.append((role, model, success, duration, inp, out, identifiers, timestamp))
    return tuple(entries)


def _load_disk_jobs(cache_path: Path) -> dict[str, Any]:
    """Load well-formed job entries from the best-effort disk cache."""
    try:
        document = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    schema = document.get("schema")
    if isinstance(schema, bool) or schema != _JOB_CACHE_SCHEMA:
        return {}
    jobs = document.get("jobs")
    return jobs if isinstance(jobs, dict) else {}


def _cached_usage(
    disk_jobs: dict[str, Any], key: str, stamp: tuple[int, int]
) -> tuple[_UsageEntry, ...] | None:
    """Return a disk-cache entry only if its schema, stamp and shape are valid."""
    entry = disk_jobs.get(key)
    if not isinstance(entry, dict):
        return None
    mtime_ns, size = entry.get("mtime_ns"), entry.get("size")
    if type(mtime_ns) is not int or type(size) is not int:
        return None
    if (mtime_ns, size) != stamp:
        return None
    raw_usage = entry.get("usage")
    if not isinstance(raw_usage, list):
        return None
    entries: list[_UsageEntry] = []
    for raw in raw_usage:
        if not isinstance(raw, list) or len(raw) != 8:
            return None
        role, model, success, duration, inp, out, identifiers, timestamp = raw
        if (not isinstance(identifiers, list) or len(identifiers) != 4
                or any(value is not None and not isinstance(value, str) for value in identifiers)):
            return None
        if not isinstance(role, str) or not (role == "coder" or role.startswith("validator:")):
            return None
        if not isinstance(model, str) or not model:
            return None
        if success is not None and not isinstance(success, bool):
            return None
        if timestamp is not None and not _valid_number(timestamp):
            return None
        valid = True
        for value in (duration, inp, out):
            if value is not None and (not _valid_number(value) or value < 0):
                valid = False
                break
        if not valid:
            return None
        entries.append((role, model, success, duration, inp, out, tuple(identifiers), timestamp))
    return tuple(entries)


def _write_disk_cache(cache_path: Path, jobs: dict[str, Any]) -> None:
    """Best-effort atomic write; reads never depend on the cache existing."""
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            cache_path, {"schema": _JOB_CACHE_SCHEMA, "jobs": jobs}
        )
    except (OSError, TypeError, ValueError):
        pass


def _collect_job_usage(project_root: Path) -> list[tuple[_UsageEntry, ...]]:
    """Return extracted usage per current job, reading only new or changed files."""
    jobs_dir = project_root / ".snodo" / "jobs"
    cache_path = project_root / ".snodo" / _JOB_CACHE_FILE
    try:
        job_dirs = sorted(path for path in jobs_dir.iterdir() if path.is_dir())
    except OSError:
        job_dirs = []

    disk_jobs: dict[str, Any] = {}
    disk_loaded = False
    current: dict[str, Any] = {}
    usages: list[tuple[_UsageEntry, ...]] = []
    changed = False

    for job_dir in job_dirs:
        state_path = job_dir / "state.json"
        key = str(state_path)
        try:
            stat_result = state_path.stat()
        except OSError:
            continue
        stamp = (stat_result.st_mtime_ns, stat_result.st_size)
        with _job_cache_lock:
            hit = _job_cache.get(key)
        if hit is not None and hit[0] == stamp:
            usage = hit[1]
        else:
            if not disk_loaded:
                disk_jobs = _load_disk_jobs(cache_path)
                disk_loaded = True
            cached = _cached_usage(disk_jobs, key, stamp)
            if cached is not None:
                usage = cached
            else:
                try:
                    text = state_path.read_text(encoding="utf-8")
                except OSError:
                    continue
                except UnicodeDecodeError:
                    usage = ()
                else:
                    try:
                        state = json.loads(text)
                    except json.JSONDecodeError:
                        usage = ()
                    else:
                        usage = _extract_job_usage(state)
                changed = True
            with _job_cache_lock:
                _job_cache[key] = (stamp, usage)
        usages.append(usage)
        current[key] = {
            "mtime_ns": stamp[0],
            "size": stamp[1],
            "usage": [list(entry) for entry in usage],
        }

    if changed:
        _write_disk_cache(cache_path, current)
    return usages


def get_model_history(
    project_root: str | Path,
    activity: str = "recon",
    models: list[str] | None = None,
) -> list[ModelStats]:
    """Return observed statistics for recon, validator, or coder model calls.

    Unknown duration, token, and price inputs remain unknown at model level:
    no partial averages conceal missing usage data.
    """
    if activity not in {"recon", "validators", "coder"}:
        raise ValueError(f"Unsupported model history activity: {activity}")

    allowed = set(models) if models is not None else None
    grouped: dict[str, list[tuple[bool | None, Any, Any, Any]]] = defaultdict(list)

    if activity in {"validators", "coder"}:
        for usage in _collect_job_usage(Path(project_root)):
            for role, model, success, duration, inp, out, _identifiers, _timestamp in usage:
                if activity == "validators":
                    if not role.startswith("validator:"):
                        continue
                elif role != "coder":
                    continue
                if allowed is not None and model not in allowed:
                    matches = [candidate for candidate in allowed if candidate.endswith("/" + model)]
                    if len(matches) != 1:
                        continue
                    model = matches[0]
                # Coder usage outcomes describe provider calls, not task gate results.
                grouped[model].append((success if activity == "validators" else None, duration, inp, out))
        if activity == "coder":
            return [ModelStats(item.model, item.calls, None, item.median_duration_ms,
                               item.avg_total_tokens, item.avg_cost_usd)
                    for item in _build_stats(grouped)]
        return _build_stats(grouped)

    root = Path(project_root)
    log_path = root / ".snodo" / "audit.log"

    for event in _audit_events(log_path):
        if event.get("event_type") != "recon_completed":
            continue
        data = event.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("usage"), list):
            continue
        succeeded = data.get("succeeded_agents")
        if not isinstance(succeeded, list):
            continue
        for item in data["usage"]:
            if not isinstance(item, dict) or not isinstance(item.get("agent"), str):
                continue
            # `model` is the configured choice and is stable across provider
            # aliases; served_model is only a fallback when that is absent.
            model = item.get("model") or item.get("served_model")
            if not isinstance(model, str) or not model or (allowed is not None and model not in allowed):
                continue
            calls = item.get("calls", 1)
            if not isinstance(calls, int) or isinstance(calls, bool) or calls < 1:
                continue
            duration = item.get("duration_ms")
            inp, out = item.get("input_tokens"), item.get("output_tokens")
            if not _valid_number(duration) or duration < 0:
                duration = None
            if not _valid_number(inp) or inp < 0:
                inp = None
            if not _valid_number(out) or out < 0:
                out = None
            grouped[model].extend((item["agent"] in succeeded, duration, inp, out) for _ in range(calls))

    return _build_stats(grouped)


def get_recent_model_history(
    project_root: str | Path,
    hours: float,
    models: list[str] | None = None,
    validator_id: str | None = None,
    now: float | datetime | None = None,
) -> list[RecentModelStats]:
    """Return recent validator call measurements within the last ``hours`` hours.

    Missing or invalid timestamps are skipped. Averages use the records that
    carry a value, and an average with no values is None. Checks are grouped by
    job, validator role, model, task_id, check_id, repair_round and attempt when
    present. Repeated checks lacking distinguishing identifiers are merged,
    including repair rounds and retries: current usage records may not carry
    either identifier. Different models in one check are grouped separately.
    Only groups entirely inside the window with known timestamps are counted;
    check duration and output averages omit groups with missing measurements.
    Duration is summed call time, not elapsed wall time.
    """
    current = time.time() if now is None else _parse_timestamp(now)
    if current is None:
        raise ValueError("now must be a valid timestamp")
    cutoff = current - float(hours) * 3600

    allowed = set(models) if models is not None else None
    grouped: dict[str, list[tuple[bool | None, Any, Any]]] = defaultdict(list)
    if allowed is not None:
        for model in allowed:
            grouped.setdefault(model, [])

    target_validator = None
    if validator_id is not None:
        prefix = "validator:"
        target_validator = (
            validator_id[len(prefix):] if validator_id.startswith(prefix) else validator_id
        )

    checks_by_model: dict[str, list[list[tuple[Any, Any, float | None]]]] = defaultdict(list)
    for usage in _collect_job_usage(Path(project_root)):
        job_checks: dict[tuple[Any, ...], list[tuple[Any, Any, float | None]]] = defaultdict(list)
        for role, model, success, duration, _inp, out, identifiers, timestamp in usage:
            if not role.startswith("validator:"):
                continue
            if target_validator is not None and role[len("validator:"):] != target_validator:
                continue
            if allowed is not None and model not in allowed:
                matches = [candidate for candidate in allowed if candidate.endswith("/" + model)]
                if len(matches) != 1:
                    continue
                model = matches[0]
            job_checks[(model, role, identifiers)].append((duration, out, timestamp))
            if timestamp is not None and cutoff <= timestamp <= current:
                grouped[model].append((success, duration, out))
        for (model, _role, _identifiers), records in job_checks.items():
            if all(ts is not None and cutoff <= ts <= current for _, _, ts in records):
                checks_by_model[model].append(records)

    return _build_recent_stats(grouped, checks_by_model)


def _build_recent_stats(
    grouped: dict[str, list[tuple[bool | None, Any, Any]]],
    checks_by_model: dict[str, list[list[tuple[Any, Any, float | None]]]],
) -> list[RecentModelStats]:
    stats: list[RecentModelStats] = []
    for model, entries in grouped.items():
        calls = len(entries)
        errors = sum(1 for success, _duration, _out in entries if success is not True)
        durations = [duration for _success, duration, _out in entries if duration is not None]
        outputs = [out for _success, _duration, out in entries if out is not None]
        checks = checks_by_model.get(model, [])
        check_durations = [sum(row[0] for row in check) / 1000 for check in checks
                           if all(row[0] is not None for row in check)]
        check_outputs = [sum(row[1] for row in check) for check in checks
                         if all(row[1] is not None for row in check)]
        stats.append(RecentModelStats(
            model=model,
            calls=calls,
            avg_seconds=sum(durations) / len(durations) / 1000 if durations else None,
            avg_output_tokens=sum(outputs) / len(outputs) if outputs else None,
            errors=errors,
            error_rate=errors / calls if calls else 0.0,
            checks=len(checks),
            avg_check_seconds=sum(check_durations) / len(check_durations) if check_durations else None,
            avg_calls_per_check=sum(map(len, checks)) / len(checks) if checks else None,
            avg_check_output_tokens=sum(check_outputs) / len(check_outputs) if check_outputs else None,
        ))
    return sorted(stats, key=lambda item: item.model)


def _build_stats(grouped: dict[str, list[tuple[bool | None, Any, Any, Any]]]) -> list[ModelStats]:
    stats: list[ModelStats] = []
    for model, entries in grouped.items():
        durations = [entry[1] for entry in entries]
        input_tokens = [entry[2] for entry in entries]
        output_tokens = [entry[3] for entry in entries]
        complete_duration = all(value is not None for value in durations)
        complete_tokens = all(value is not None for value in input_tokens + output_tokens)
        avg_tokens = (
            sum(a + b for a, b in zip(input_tokens, output_tokens)) / len(entries)
            if complete_tokens else None
        )
        # Look the rates up once per model: a catalog lookup per entry made
        # history scans of ~100k calls take about an hour.
        rates = _model_rates(model)
        costs = [
            _cost_from_rates(rates, a, b) if a is not None and b is not None else None
            for a, b in zip(input_tokens, output_tokens)
        ]
        avg_cost = sum(costs) / len(costs) if costs and all(v is not None for v in costs) else None
        stats.append(ModelStats(
            model=model,
            calls=len(entries),
            successes=sum(1 for entry in entries if entry[0] is True),
            median_duration_ms=statistics.median(durations) if complete_duration else None,
            avg_total_tokens=avg_tokens,
            avg_cost_usd=avg_cost,
        ))
    return sorted(stats, key=lambda item: item.model)
