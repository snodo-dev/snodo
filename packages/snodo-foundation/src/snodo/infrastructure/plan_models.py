"""Read validator model names from recorded task job usage."""

from __future__ import annotations

import json
import math
from pathlib import Path

from snodo.infrastructure.plan_files import _inside, _jobs, _metadata
from snodo.infrastructure.plan_task_spec import _safe_name

_MAX_BYTES = 16 * 1024 * 1024


def _models(job, jobs):
    path = _inside(job / 'state.json', jobs)
    try:
        if path is None or not path.is_file() or path.stat().st_size > _MAX_BYTES:
            return {}
        with path.open('rb') as file:
            state = json.loads(file.read(_MAX_BYTES))
        usage = state.get('usage') if isinstance(state, dict) else None
        if not isinstance(usage, list):
            return {}
        latest = {}
        for entry in usage:
            if not isinstance(entry, dict):
                continue
            role, timestamp = entry.get('role'), entry.get('timestamp')
            if not isinstance(role, str) or not role.startswith('validator:') or not role[10:]:
                continue
            model = entry.get('served_model')
            if not isinstance(model, str) or not model:
                model = entry.get('model')
            if not isinstance(model, str) or not model:
                continue
            # Numeric timestamps take precedence over strings in mixed histories.
            if isinstance(timestamp, str):
                key = (0, timestamp)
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
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        return {}


def validator_models(project_path, plan_name, task_ids):
    """Return models from each task's newest plan job with validator usage."""
    try:
        if not _safe_name(plan_name):
            return {}
        tasks = {task for task in task_ids if isinstance(task, str)}
        root = (Path(project_path) / '.snodo').resolve(strict=True)
        jobs = _inside(root / 'jobs', root)
        if jobs is None or not jobs.is_dir():
            return {}
        result = {}
        for job in _jobs(root):
            try:
                meta = _metadata(job, jobs)
                task = meta.get('task_id')
                if isinstance(task, str) and task in tasks and not result.get(task) and meta.get('task_plan') == plan_name:
                    result[task] = _models(job, jobs)
                if tasks and all(result.get(task) for task in tasks):
                    break
            except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
                continue
        return result
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        return {}
