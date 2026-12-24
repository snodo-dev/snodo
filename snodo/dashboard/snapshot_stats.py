"""Read-only, bounded model usage and landed-work statistics for dashboards."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any


def _stamp(value: Any) -> datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (OverflowError, OSError, TypeError, ValueError):
        pass
    return None


def _num(row: dict, key: str) -> float | None:
    value = row.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _row_tokens(row: dict) -> tuple[float, float]:
    """Return (cached, prompt) tokens for one row on a common basis."""
    cache = max(0.0, _num(row, "cache_read_tokens") or 0.0)
    input_tokens = max(0.0, _num(row, "input_tokens") or 0.0)
    prompt_tokens = _num(row, "prompt_tokens")
    if prompt_tokens is not None:
        prompt_basis = max(input_tokens, prompt_tokens, cache)
    elif cache > input_tokens:
        prompt_basis = input_tokens + cache
    else:
        prompt_basis = input_tokens
    return cache, prompt_basis


def _cache_totals(rows: list[dict]) -> tuple[float, float, bool]:
    """Return cached prompt tokens and total prompt tokens on a common basis."""
    cached = 0.0
    prompt = 0.0
    has_cache_data = False
    for row in rows:
        if _num(row, "cache_read_tokens") is None:
            continue
        has_cache_data = True
        cache, prompt_basis = _row_tokens(row)
        cached += cache
        prompt += prompt_basis
    return cached, prompt, has_cache_data


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _empty_model(model: str) -> dict:
    return {"model": model, "providers": [], "roles": [], "calls": 0,
            "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
            "cache_hit_pct": None, "model_seconds": 0.0,
            "output_tokens_per_second": None, "median_call_seconds": None,
            "cost": None, "estimated_cost_calls": 0, "landed": 0,
            "first_try_landed": 0, "first_try_rate": None}


def _load_estimator():
    """Return a per-row estimator that never raises, or None if unavailable."""
    try:
        from snodo.infrastructure.model_price_estimate import estimate_cost
    except Exception:
        return None

    def estimate(row: dict) -> float | None:
        try:
            cache, prompt = _row_tokens(row)
            uncached = max(0.0, prompt - cache)
            output = max(0.0, _num(row, "output_tokens") or 0.0)
            value = estimate_cost(row["model"], uncached, cache, output)
        except Exception:
            return None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
            return float(value)
        return None

    return estimate


def _priced_calls(rows: list[dict], estimate) -> tuple[float | None, int]:
    """Sum recorded positive costs and estimated costs for one model's calls."""
    total: float | None = None
    estimated = 0
    for row in rows:
        recorded = _num(row, "cost")
        if recorded is not None and recorded > 0:
            value = recorded
        else:
            value = estimate(row) if estimate is not None else None
            if value is None:
                continue
            estimated += 1
        total = value if total is None else total + value
    return total, estimated


def model_stats(project_path: str | Path, window_days: int, now: datetime | None = None) -> dict:
    """Aggregate recorded usage and completed-task attribution in a UTC window."""
    root = Path(project_path)
    current = now or datetime.now(timezone.utc)
    current = current.replace(tzinfo=timezone.utc) if current.tzinfo is None else current.astimezone(timezone.utc)
    days = max(1, int(window_days))
    first_day = current.date() - timedelta(days=days - 1)
    start = datetime.combine(first_day, time.min, timezone.utc)
    usage: list[dict] = []
    seen: set[tuple] = set()
    for kind in ("jobs", "tasks"):
        try:
            paths = sorted((root / ".snodo" / kind).glob("*/state.json"))
        except OSError:
            paths = []
        for path in paths:
            records = _read(path).get("usage", [])
            if not isinstance(records, list):
                continue
            for raw in records:
                if not isinstance(raw, dict):
                    continue
                stamp = _stamp(raw.get("timestamp"))
                if stamp is None or not start <= stamp <= current or not isinstance(raw.get("model"), str):
                    continue
                identity = json.dumps([raw.get(key) for key in ("job_id", "task_id", "timestamp", "model", "role", "input_tokens", "output_tokens")], sort_keys=True, default=str)
                if identity in seen:
                    continue
                seen.add(identity)
                usage.append({**raw, "_stamp": stamp})

    groups: dict[str, list[dict]] = defaultdict(list)
    task_coders: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in usage:
        groups[row["model"]].append(row)
        if row.get("role") == "coder" and isinstance(row.get("task_id"), str):
            task_coders[row["task_id"]][row["model"]] += 1

    landed_tasks: list[tuple[str, bool]] = []
    unassigned = 0
    try:
        from snodo.dashboard.providers import DashboardDataProvider
        from snodo.web.flow import _task_records, _timestamp, blocked_attempts
        tasks = [task for task in DashboardDataProvider(str(root)).get_tasks("")
                 if task.get("status") == "completed" and task.get("task_id")]
        states = _task_records(root)
        for task in tasks:
            task_id = task["task_id"]
            completed = _timestamp(states.get(task_id, {}).get("completed_at"))
            if completed is None or not start <= completed <= current:
                continue
            task_refs = {task_id, task.get("task_ref", "")}
            coders: dict[str, int] = defaultdict(int)
            for recorded_id, models_for_task in task_coders.items():
                if recorded_id in task_refs or recorded_id.rsplit(":", 1)[-1] == task_id or recorded_id.rsplit("/", 1)[-1] == task_id:
                    for model, calls in models_for_task.items():
                        coders[model] += calls
            if not coders:
                unassigned += 1
                continue
            coder = max(coders, key=coders.get)
            task_dir = root / ".snodo" / "tasks" / task_id
            state = states.get(task_id, {})
            halt = state.get("halt") if isinstance(state.get("halt"), dict) else {}
            known = isinstance(halt.get("attempts"), dict) and isinstance(halt["attempts"].get("total"), (int, float))
            blocked = bool(blocked_attempts(task_dir))
            if blocked:
                known = True
            landed_tasks.append((coder, bool(known and not blocked)))
    except (OSError, TypeError, ValueError):
        pass

    models = []
    estimator = _load_estimator()
    for name, rows in groups.items():
        item = _empty_model(name)
        item["providers"] = sorted({r["provider"] for r in rows if isinstance(r.get("provider"), str)})
        item["roles"] = sorted({r["role"] for r in rows if isinstance(r.get("role"), str)})
        item["calls"] = len(rows)
        for key in ("input_tokens", "output_tokens", "cache_read_tokens"):
            item[key] = sum(_num(r, key) or 0 for r in rows)
        cached, prompt, has_cache_data = _cache_totals(rows)
        item["cache_hit_pct"] = cached / prompt * 100 if has_cache_data and prompt else None
        durations = [_num(r, "duration_ms") / 1000 for r in rows if _num(r, "duration_ms") is not None and _num(r, "duration_ms") >= 0]
        item["model_seconds"] = sum(durations)
        timed_output = sum(_num(r, "output_tokens") or 0 for r in rows if _num(r, "output_tokens") is not None and _num(r, "duration_ms") is not None and _num(r, "duration_ms") > 0)
        timed_seconds = sum(_num(r, "duration_ms") / 1000 for r in rows if _num(r, "output_tokens") is not None and _num(r, "duration_ms") is not None and _num(r, "duration_ms") > 0)
        item["output_tokens_per_second"] = timed_output / timed_seconds if timed_seconds else None
        item["median_call_seconds"] = median(durations) if durations else None
        item["cost"], item["estimated_cost_calls"] = _priced_calls(rows, estimator)
        for coder, first_try in landed_tasks:
            if coder == name:
                item["landed"] += 1
                item["first_try_landed"] += int(first_try)
        item["first_try_rate"] = item["first_try_landed"] / item["landed"] if item["landed"] else None
        models.append(item)
    models.sort(key=lambda item: item["calls"], reverse=True)
    by_day = { (first_day + timedelta(days=i)).isoformat(): {"date": (first_day + timedelta(days=i)).isoformat(), "input_tokens": 0, "output_tokens": 0} for i in range(days) }
    for row in usage:
        bucket = by_day.get(row["_stamp"].date().isoformat())
        if bucket is not None:
            bucket["input_tokens"] += _num(row, "input_tokens") or 0
            bucket["output_tokens"] += _num(row, "output_tokens") or 0
    totals = {key: sum(item[key] or 0 for item in models) for key in ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "model_seconds", "estimated_cost_calls")}
    cache_rows = [row for rows in groups.values() for row in rows]
    cached, prompt, has_cache_data = _cache_totals(cache_rows)
    totals["cache_hit_pct"] = cached / prompt * 100 if has_cache_data and prompt else None
    costs = [item["cost"] for item in models if item["cost"] is not None]
    totals["cost"] = sum(costs) if costs else None
    return {"window_days": days, "models": models, "totals": totals, "by_day": list(by_day.values()),
            "notes": [f"{unassigned} landed tasks had no coder record and are not attributed."]}


def merge_model_stats(parts: list[dict]) -> dict:
    """Combine project summaries, recomputing rates and percentages from totals."""
    parts = [part for part in parts if isinstance(part, dict)]
    grouped: dict[str, dict] = {}
    day_rows: dict[str, dict] = {}
    for part in parts:
        for item in part.get("models", []):
            name = item.get("model")
            if not isinstance(name, str):
                continue
            target = grouped.setdefault(name, _empty_model(name))
            for key in ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "model_seconds", "landed", "first_try_landed", "estimated_cost_calls"):
                target[key] += item.get(key) or 0
            if "cache_read_tokens" in item:
                rate = item.get("cache_hit_pct")
                cache = item.get("cache_read_tokens") or 0
                if rate is not None and rate > 0:
                    prompt = cache * 100 / rate
                else:
                    input_tokens = item.get("input_tokens") or 0
                    prompt = input_tokens + cache if cache > input_tokens else input_tokens
                target["_cache_prompt_tokens"] = target.get("_cache_prompt_tokens", 0) + prompt
                target["_has_cache_data"] = True
            for key in ("providers", "roles"):
                target[key] = sorted(set(target[key]) | set(item.get(key, [])))
            if item.get("cost") is not None:
                target["cost"] = (target["cost"] or 0) + item["cost"]
            target["_weighted_median"] = target.get("_weighted_median", 0) + (item.get("median_call_seconds") or 0) * (item.get("calls") or 0)
            target["_median_weight"] = target.get("_median_weight", 0) + (item.get("calls") or 0)
        for row in part.get("by_day", []):
            day = row.get("date")
            if day:
                dest = day_rows.setdefault(day, {"date": day, "input_tokens": 0, "output_tokens": 0})
                dest["input_tokens"] += row.get("input_tokens") or 0
                dest["output_tokens"] += row.get("output_tokens") or 0
    models = list(grouped.values())
    for item in models:
        prompt = item.pop("_cache_prompt_tokens", 0)
        has_cache_data = item.pop("_has_cache_data", False)
        item["cache_hit_pct"] = item["cache_read_tokens"] / prompt * 100 if has_cache_data and prompt else (0 if has_cache_data else None)
        item["output_tokens_per_second"] = item["output_tokens"] / item["model_seconds"] if item["model_seconds"] else None
        item["median_call_seconds"] = item.pop("_weighted_median", 0) / item.pop("_median_weight", 1)
        item["first_try_rate"] = item["first_try_landed"] / item["landed"] if item["landed"] else None
    models.sort(key=lambda item: item["calls"], reverse=True)
    totals = {key: sum(item[key] or 0 for item in models) for key in ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "model_seconds", "estimated_cost_calls")}
    prompt = sum(
        item["cache_read_tokens"] * 100 / item["cache_hit_pct"]
        if item["cache_hit_pct"] and item["cache_hit_pct"] > 0
        else item["input_tokens"] + item["cache_read_tokens"]
        if item["cache_read_tokens"] > item["input_tokens"]
        else item["input_tokens"]
        for item in models if item["cache_hit_pct"] is not None
    )
    has_cache_data = any(item["cache_hit_pct"] is not None for item in models)
    totals["cache_hit_pct"] = totals["cache_read_tokens"] / prompt * 100 if has_cache_data and prompt else (0 if has_cache_data else None)
    costs = [item["cost"] for item in models if item["cost"] is not None]
    totals["cost"] = sum(costs) if costs else None
    days = max((part.get("window_days", 0) for part in parts), default=0)
    no_coder = sum(int(note.split()[0]) for part in parts for note in part.get("notes", []) if note.endswith("landed tasks had no coder record and are not attributed."))
    notes = [f"{no_coder} landed tasks had no coder record and are not attributed."]
    return {"window_days": days, "models": models, "totals": totals, "by_day": [day_rows[k] for k in sorted(day_rows)], "notes": notes}
