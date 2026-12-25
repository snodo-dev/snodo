"""Aggregate recorded model usage across all jobs belonging to a plan."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from snodo.infrastructure.plan_files import _inside, _metadata
from snodo.infrastructure.plan_task_spec import _safe_name

_MAX_BYTES = 16 * 1024 * 1024


def _number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and (not isinstance(value, float) or math.isfinite(value)))


def _timestamp(value):
    if _number(value):
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _entries(job, jobs):
    path = _inside(job / 'state.json', jobs)
    try:
        if path is None or not path.is_file() or path.stat().st_size > _MAX_BYTES:
            return []
        with path.open('rb') as file:
            state = json.loads(file.read(_MAX_BYTES))
        usage = state.get('usage') if isinstance(state, dict) else None
        return usage if isinstance(usage, list) else []
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        return []


def plan_usage(project_path, plan_name, task_ids, since=None):
    """Return usage totals from matching jobs, optionally starting at an epoch time."""
    result = {'input_tokens': None, 'output_tokens': None, 'generation_seconds': None, 'calls': 0}
    try:
        if not _safe_name(plan_name):
            return result
        tasks = {task for task in task_ids if isinstance(task, str)}
        root = (Path(project_path) / '.snodo').resolve(strict=True)
        jobs = _inside(root / 'jobs', root)
        if jobs is None or not jobs.is_dir():
            return result
        for path in jobs.iterdir():
            try:
                job = _inside(path, jobs)
                if job is None or not job.is_dir():
                    continue
                meta = _metadata(job, jobs)
                task = meta.get('task_id')
                if not isinstance(task, str) or task not in tasks or meta.get('task_plan') != plan_name:
                    continue
                for entry in _entries(job, jobs):
                    if not isinstance(entry, dict):
                        continue
                    if since is not None:
                        timestamp = _timestamp(entry.get('timestamp'))
                        if timestamp is None or timestamp < since:
                            continue
                    contributed = False
                    for key in ('input_tokens', 'output_tokens'):
                        value = entry.get(key)
                        if _number(value) and value >= 0:
                            result[key] = (result[key] if result[key] is not None else 0) + value
                            contributed = True
                    duration, output = entry.get('duration_ms'), entry.get('output_tokens')
                    if _number(duration) and duration > 0 and _number(output) and output > 0:
                        result['generation_seconds'] = (result['generation_seconds'] or 0) + duration / 1000
                        contributed = True
                    if contributed:
                        result['calls'] += 1
            except (OSError, ValueError, TypeError, RuntimeError, RecursionError, OverflowError):
                continue
        return result
    except Exception:
        return result
