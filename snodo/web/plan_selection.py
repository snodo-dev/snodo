"""Read validator selector decisions from the newest plan job logs."""

from importlib import import_module
from pathlib import Path

from snodo.web.plan_stage import _inside, _jobs, _metadata, _tail
from snodo.web.task_spec import _safe_name


def _selection(job, jobs):
    log = _tail(job, jobs)
    if not log:
        return {}
    parse = import_module('snodo.dashboard.snapshot_runs').parse_validator_progress
    lines = log['text'].splitlines()
    result = {}
    for line in lines:
        for entry in parse(line):
            if entry['state'] == 'selecting' and entry['model'] is not None:
                result[entry['validator_id']] = {
                    'model': entry['model'], 'decided_by': entry['decided_by'],
                    'probability': entry['probability'],
                }
    return result


def validator_selection(project_path, plan_name, task_ids):
    """Return selector decisions from each task's newest matching plan job."""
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
                if isinstance(task, str) and task in tasks and task not in result and meta.get('task_plan') == plan_name:
                    result[task] = {}
                    result[task] = _selection(job, jobs)
            except Exception:
                continue
        return result
    except Exception:
        return {}
