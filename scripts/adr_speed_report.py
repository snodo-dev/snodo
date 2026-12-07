#!/usr/bin/env python
"""Summarize local ADR validator usage records for speed comparisons."""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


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


def load_records(root: Path):
    """Read job and task usage, retaining one copy of duplicated calls."""
    seen, records = set(), []
    for kind in ("jobs", "tasks"):
        for state_path in sorted((root / ".snodo" / kind).glob("*/state.json")):
            try:
                state = json.loads(state_path.read_text())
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
                record = dict(raw)
                record["_timestamp"] = stamp
                key = (raw.get("job_id"), raw.get("task_id"), raw.get("timestamp"),
                       raw.get("role"), raw.get("input_tokens"))
                if key in seen:
                    continue
                seen.add(key)
                records.append(record)
    return records


def _number(record, key):
    try:
        return float(record.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def analyze(records, role="validator:adr", days=14):
    matches = [r for r in records if r.get("role") == role]
    if not matches:
        return [], []
    cutoff = max(r["_timestamp"] for r in matches) - days * 86400
    filtered = [r for r in matches if r["_timestamp"] >= cutoff]
    filtered.sort(key=lambda r: r["_timestamp"])
    groups = []
    by_key = defaultdict(list)
    for record in filtered:
        by_key[(record.get("job_id"), record.get("task_id"), record.get("provider"))].append(record)
    for calls in by_key.values():
        current = []
        for call in calls:
            if current and call["_timestamp"] - current[-1]["_timestamp"] > 300:
                groups.append(current)
                current = []
            current.append(call)
        if current:
            groups.append(current)
    return filtered, groups


def _percentile(values, percentile):
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def _median(values):
    return _percentile(values, .5) if len(values) % 2 else (
        (sorted(values)[len(values)//2 - 1] + sorted(values)[len(values)//2]) / 2 if values else 0
    )


def render(records, groups, role):
    if not records:
        return f"No usage records matched role {role!r} and the requested time window."
    total_input = sum(_number(r, "input_tokens") for r in records)
    cache = sum(_number(r, "cache_read_tokens") for r in records)
    total_time = sum(_number(r, "duration_ms") for r in records) / 1000
    lines = ["Overall", f"  calls: {len(records)} | input tokens: {total_input:.0f} | cache hit: {cache / total_input * 100 if total_input else 0:.1f}% | model seconds: {total_time:.1f}"]
    durations = [sum(_number(r, "duration_ms") for r in group) / 1000 for group in groups]
    turns = [len(group) for group in groups]
    first = [ _number(min(g, key=lambda r:r["_timestamp"]), "input_tokens") for g in groups ]
    last = [ _number(max(g, key=lambda r:r["_timestamp"]), "input_tokens") for g in groups ]
    long_time = sum(d for d, n in zip(durations, turns) if n > 30)
    lines += ["Validations", f"  count: {len(groups)} | turns median/p90: {_median(turns):g}/{_percentile(turns,.9):g} | seconds median/p90: {_median(durations):.1f}/{_percentile(durations,.9):.1f}", f"  first input tokens median: {_median(first):.0f} | last input tokens median: {_median(last):.0f} | time in >30-turn validations: {long_time / total_time * 100 if total_time else 0:.1f}%", "By provider and served model", "provider | served model | calls | validations | turns median | seconds median | output tokens/validation median | total time share"]
    buckets = defaultdict(list)
    for g in groups:
        for r in g:
            buckets[(r.get("provider") or "n/a", r.get("served_model") or "n/a")].append(r)
    for (provider, model), calls in sorted(buckets.items()):
        gs = [g for g in groups if any(r in calls for r in g)]
        secs = [sum(_number(r,"duration_ms") for r in g)/1000 for g in gs]
        outs = [sum(_number(r,"output_tokens") for r in g) for g in gs]
        share = sum(secs) / total_time * 100 if total_time else 0
        lines.append(f"{provider} | {model} | {len(calls)} | {len(gs)} | {_median([len(g) for g in gs]):g} | {_median(secs):.1f} | {_median(outs):.0f} | {share:.1f}%")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--days", type=float, default=14)
    parser.add_argument("--role", default="validator:adr")
    args = parser.parse_args(argv)
    records, groups = analyze(load_records(args.root), args.role, args.days)
    print(render(records, groups, args.role))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
