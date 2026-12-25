"""Read validator selector decisions from the newest plan job logs."""

from pathlib import Path

from snodo.infrastructure.plan_files import _inside, _jobs, _metadata, _tail
from snodo.infrastructure.plan_selection_log import inline_selection
from snodo.infrastructure.plan_task_spec import _safe_name
from snodo.infrastructure.validator_progress import parse_validator_progress

_RUN_LOG_BYTES = 8 * 1024 * 1024
_RUN_CANDIDATES = 50
_HEADER_LINES = 20


def _selection(job, jobs):
    log = _tail(job, jobs)
    if not log:
        return {}
    lines = log['text'].splitlines()
    result = {}
    for line in lines:
        for entry in parse_validator_progress(line):
            if entry['state'] == 'selecting' and entry['model'] is not None:
                result[entry['validator_id']] = {
                    'model': entry['model'], 'decided_by': entry['decided_by'],
                    'probability': entry['probability'],
                }
    return result


def _run_candidate(meta):
    if meta.get('task_plan'):
        return False
    return bool(meta.get('queue_run') or meta.get('plan_name') or meta.get('plan'))


def _log_path(job, jobs):
    path = _inside(job / 'stdout.log', jobs)
    try:
        if path is None or not path.is_file():
            return None
        return path
    except OSError:
        return None


def _log_time(job, jobs):
    path = _log_path(job, jobs)
    if path is None:
        return None
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _run_log(job, jobs, plan_name):
    path = _log_path(job, jobs)
    if path is None:
        return None
    try:
        mtime = path.stat().st_mtime_ns
        header = ('Plan: ' + plan_name).encode('utf-8')
        with path.open('rb') as file:
            found = False
            for _ in range(_HEADER_LINES):
                line = file.readline()
                if not line:
                    break
                if line.rstrip(b'\r\n') == header:
                    found = True
                    break
            if not found:
                return None
            file.seek(0)
            data = file.read(_RUN_LOG_BYTES)
        return {'mtime': mtime, 'text': data.decode('utf-8', errors='replace')}
    except (OSError, UnicodeError):
        return None


def validator_selection(project_path, plan_name, task_ids):
    """Return selector decisions from each task's newest plan job or inline run."""
    try:
        if not _safe_name(plan_name):
            return {}
        tasks = {task for task in task_ids if isinstance(task, str)}
        if not tasks:
            return {}
        root = (Path(project_path) / '.snodo').resolve(strict=True)
        jobs = _inside(root / 'jobs', root)
        if jobs is None or not jobs.is_dir():
            return {}
        ticket = {}
        run_jobs = []
        for job in _jobs(root):
            try:
                meta = _metadata(job, jobs)
            except Exception:
                continue
            task = meta.get('task_id')
            if (isinstance(task, str) and task in tasks and task not in ticket
                    and meta.get('task_plan') == plan_name):
                ticket[task] = job
            if len(run_jobs) < _RUN_CANDIDATES and _run_candidate(meta):
                run_jobs.append(job)
            if len(run_jobs) >= _RUN_CANDIDATES and len(ticket) == len(tasks):
                break
        result = {}
        best = {}
        for task, job in ticket.items():
            try:
                mtime = _log_time(job, jobs)
                if mtime is None:
                    mtime = job.stat().st_mtime_ns
                best[task] = mtime
                result[task] = {}
                result[task] = _selection(job, jobs)
            except Exception:
                result.setdefault(task, {})
                best.setdefault(task, -1)
        for job in run_jobs:
            try:
                log = _run_log(job, jobs, plan_name)
                if log is None:
                    continue
                selected = inline_selection(log['text'], plan_name)
                if not isinstance(selected, dict):
                    continue
                for task, records in selected.items():
                    if task not in tasks or not isinstance(records, dict):
                        continue
                    if task not in best or log['mtime'] > best[task]:
                        result[task] = records
                        best[task] = log['mtime']
            except Exception:
                continue
        return result
    except Exception:
        return {}
