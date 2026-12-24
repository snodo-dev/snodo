"""Read-only aggregation of local model usage records."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_LONG_TURNS = 30


def _timestamp(value):
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None


def _number(record, key):
    try:
        return float(record.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def _cache_totals(records):
    """Return cached prompt tokens and total prompt tokens on a common basis."""
    cached = 0.0
    prompt = 0.0
    has_cache_data = False
    for record in records:
        raw_cache = record.get("cache_read_tokens")
        if not isinstance(raw_cache, (int, float)) or isinstance(raw_cache, bool):
            continue
        has_cache_data = True
        cache = max(0.0, float(raw_cache))
        raw_input = record.get("input_tokens")
        input_tokens = max(0.0, float(raw_input)) if isinstance(raw_input, (int, float)) and not isinstance(raw_input, bool) else 0.0
        raw_prompt = record.get("prompt_tokens")
        prompt_tokens = float(raw_prompt) if isinstance(raw_prompt, (int, float)) and not isinstance(raw_prompt, bool) else None
        if prompt_tokens is not None:
            prompt_basis = max(input_tokens, prompt_tokens, cache)
        elif cache > input_tokens:
            prompt_basis = input_tokens + cache
        else:
            prompt_basis = input_tokens
        cached += cache
        prompt += prompt_basis
    return cached, prompt, has_cache_data


def _percentile(values, percentile):
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def _median(values):
    if not values:
        return 0
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _empty(root, days, role):
    from snodo.cli.json_output import schema_name

    return {
        "schema": schema_name("models-usage-stats"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window_days": days, "role": role, "empty": True,
        "overall": {"calls": 0, "input_tokens": 0, "cache_hit_pct": 0.0, "model_seconds": 0.0},
        "validations": {"count": 0, "turns_median": 0, "turns_p90": 0,
                        "seconds_median": 0.0, "seconds_p90": 0.0,
                        "first_input_tokens_median": 0, "last_input_tokens_median": 0,
                        "long_validation_turns": _LONG_TURNS, "time_in_long_validations_pct": 0.0},
        "routes": [],
    }


def build_usage_stats(project_root, days=14, role="validator:adr"):
    """Aggregate recent usage records into a stable JSON-friendly structure."""
    root = Path(project_root)
    records, seen = [], set()
    try:
        for kind in ("jobs", "tasks"):
            for path in sorted((root / ".snodo" / kind).glob("*/state.json")):
                try:
                    state = json.loads(path.read_text())
                except (OSError, json.JSONDecodeError):
                    continue
                usage = state.get("usage", []) if isinstance(state, dict) else []
                if not isinstance(usage, list):
                    continue
                for raw in usage:
                    if not isinstance(raw, dict) or not raw.get("role"):
                        continue
                    stamp = _timestamp(raw.get("timestamp"))
                    if stamp is None:
                        continue
                    key = tuple(raw.get(k) for k in ("job_id", "task_id", "timestamp", "role", "input_tokens"))
                    if key in seen:
                        continue
                    seen.add(key)
                    records.append({**raw, "_timestamp": stamp})
    except OSError:
        pass
    matches = [r for r in records if r.get("role") == role]
    if matches:
        cutoff = max(r["_timestamp"] for r in matches) - days * 86400
        matches = sorted((r for r in matches if r["_timestamp"] >= cutoff), key=lambda r: r["_timestamp"])
    if not matches:
        return _empty(root, days, role)

    by_validation = defaultdict(list)
    for record in matches:
        by_validation[(record.get("job_id"), record.get("task_id"), record.get("provider"))].append(record)
    groups = []
    for calls in by_validation.values():
        group = []
        for call in calls:
            if group and call["_timestamp"] - group[-1]["_timestamp"] > 300:
                groups.append(group)
                group = []
            group.append(call)
        if group:
            groups.append(group)

    def seconds(rs):
        return sum(_number(r, "duration_ms") for r in rs) / 1000
    total_seconds = seconds(matches)
    durations = [seconds(g) for g in groups]
    turns = [len(g) for g in groups]
    first = [_number(min(g, key=lambda r: r["_timestamp"]), "input_tokens") for g in groups]
    last = [_number(max(g, key=lambda r: r["_timestamp"]), "input_tokens") for g in groups]
    long_seconds = sum(d for d, n in zip(durations, turns) if n > _LONG_TURNS)
    total_input = sum(_number(r, "input_tokens") for r in matches)
    cached_tokens, prompt_tokens, has_cache_data = _cache_totals(matches)
    cache_hit_pct = round(cached_tokens / prompt_tokens * 100, 1) if has_cache_data and prompt_tokens else 0.0
    from snodo.cli.json_output import schema_name
    routes = []
    buckets = defaultdict(list)
    for record in matches:
        buckets[(record.get("provider") or "n/a", record.get("served_model") or "n/a")].append(record)
    for (provider, model), calls in buckets.items():
        call_ids = {id(r) for r in calls}
        route_groups = [g for g in groups if any(id(r) in call_ids for r in g)]
        route_seconds = seconds(calls)
        output = sum(_number(r, "output_tokens") for r in calls)
        routes.append({"provider": provider, "served_model": model, "calls": len(calls),
                       "validations": len(route_groups), "turns_median": _median([len(g) for g in route_groups]),
                       "seconds_median": round(_median([seconds(g) for g in route_groups]), 1),
                       "output_tokens_per_validation_median": round(_median([sum(_number(r, "output_tokens") for r in g if id(r) in call_ids) for g in route_groups])),
                       "output_tokens_per_second": round(output / route_seconds, 1) if route_seconds else 0.0,
                       "time_share_pct": round(route_seconds / total_seconds * 100, 1) if total_seconds else 0.0})
    routes.sort(key=lambda item: item["time_share_pct"], reverse=True)
    return {"schema": schema_name("models-usage-stats"), "generated_at": datetime.now(timezone.utc).isoformat(),
            "window_days": days, "role": role, "empty": False,
            "overall": {"calls": len(matches), "input_tokens": round(total_input),
                        "cache_hit_pct": cache_hit_pct,
                        "model_seconds": round(total_seconds, 1)},
            "validations": {"count": len(groups), "turns_median": _median(turns), "turns_p90": _percentile(turns, .9),
                            "seconds_median": round(_median(durations), 1), "seconds_p90": round(_percentile(durations, .9), 1),
                            "first_input_tokens_median": round(_median(first)), "last_input_tokens_median": round(_median(last)),
                            "long_validation_turns": _LONG_TURNS,
                            "time_in_long_validations_pct": round(long_seconds / total_seconds * 100, 1) if total_seconds else 0.0},
            "routes": routes}
