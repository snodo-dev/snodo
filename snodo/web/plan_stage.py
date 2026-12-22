"""Read recorded evidence for a plan stage without modifying project state."""

from __future__ import annotations

import heapq
import json
import re
from pathlib import Path

import yaml

from snodo.web.plan_audit import read_plan_events
from snodo.web.plan_detail import _plan_dir, _read_file
from snodo.web.task_spec import _safe_name

MAX_LOG_BYTES = 200 * 1024
MAX_JOBS = 500
_WAVE = re.compile(r"^\s*Wave\s+([^\s:]+):", re.MULTILINE)
_SECRET = re.compile(
    r"(?i)\b(?:sndo_|sk-|ghp_)[a-z0-9_\-]+|\bAKIA[A-Z0-9]{16}\b"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?<=Bearer )[A-Za-z0-9._~+/=-]+"
    r"|(?<=bearer )[A-Za-z0-9._~+/=-]+"
    r"|(?i:(?:token|api_key|api-key|password|secret|authorization))\s*[=:]\s*[\"']?[^\s\"',}]+"
    r"|https?://[^\s/@:]+:[^\s/@]+@[^\s/]+"
    r"|-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|\Z)"
)


def _redact(value):
    if isinstance(value, str):
        return _SECRET.sub('[redacted]', value)
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    return value


def _inside(path, root):
    try:
        resolved = path.resolve(strict=True)
        return resolved if resolved.is_relative_to(root) else None
    except (OSError, RuntimeError):
        return None


def _jobs(root):
    jobs = _inside(root / 'jobs', root)
    if jobs is None or not jobs.is_dir():
        return []
    def entries():
        try:
            for path in jobs.iterdir():
                resolved = _inside(path, jobs)
                if resolved is not None and resolved.is_dir():
                    try:
                        yield (path.stat().st_mtime_ns, path.name, resolved)
                    except OSError:
                        continue
        except OSError:
            return
    return [entry[2] for entry in heapq.nlargest(MAX_JOBS, entries())]


def _metadata(job, root):
    path = _inside(job / 'task.json', root)
    try:
        if path is None or not path.is_file():
            return {}
        with path.open('rb') as file:
            value = json.loads(file.read(128 * 1024))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _tail(job, root):
    path = _inside(job / 'stdout.log', root)
    try:
        if path is None or not path.is_file():
            return None
        with path.open('rb') as file:
            file.seek(0, 2)
            size = file.tell()
            file.seek(max(0, size - MAX_LOG_BYTES))
            text = file.read(MAX_LOG_BYTES).decode('utf-8', errors='replace')
        return {'source': str(path.relative_to(root)), 'text': text, 'truncated': size > MAX_LOG_BYTES}
    except OSError:
        return None


def _validator_text(text, agent):
    lines = text.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines)
               if re.search(r'(?<![\w.-])' + re.escape(agent) + r'(?![\w.-])', line)]
    selected = set()
    for index in matches:
        selected.update(range(max(0, index - 2), min(len(lines), index + 4)))
    return ''.join(line for i, line in enumerate(lines) if i in selected)


def _queue_text(text, kind, ref):
    waves = list(_WAVE.finditer(text))
    if kind == 'wave':
        for index, match in enumerate(waves):
            if match.group(1) == ref:
                return text[match.start():waves[index + 1].start() if index + 1 < len(waves) else len(text)]
        return None
    if not waves:
        return text
    header = text[:waves[0].start()]
    summary = re.search(r'^\s*Plan progress:.*', text[waves[-1].end():], re.MULTILINE)
    return header + ('\n' + text[waves[-1].end():][summary.start():] if summary else '')


def build_stage_detail(project_path, plan_name, kind, ref, agent=None):
    """Return a stage's compact audit events and bounded, redacted log evidence."""
    if (kind not in ('plan', 'wave', 'task', 'agent') or not _safe_name(plan_name)
            or not _safe_name(ref) or (agent is not None and not _safe_name(agent))
            or (kind == 'agent' and agent is None)):
        return None
    project = Path(project_path)
    try:
        root = (project / '.snodo').resolve(strict=True)
        directory = _plan_dir(project, plan_name)
        if directory is None or not directory.is_relative_to(root):
            return None
        data = _read_file(directory, 'plan.yml', yaml.safe_load)
        waves = data.get('waves', [])
        if not isinstance(waves, list):
            waves = []
        wave_tasks = {str(w['id']): [t for t in w.get('tasks', []) if isinstance(t, str)]
                      for w in waves if isinstance(w, dict) and 'id' in w and isinstance(w.get('tasks', []), list)}
        all_tasks = {task for tasks in wave_tasks.values() for task in tasks}
        if ((kind == 'plan' and ref != plan_name) or (kind == 'wave' and ref not in wave_tasks)
                or (kind in ('task', 'agent') and ref not in all_tasks)):
            return None
        task_ids = list(all_tasks if kind == 'plan' else wave_tasks[ref] if kind == 'wave' else [ref])
        audit = _inside(root / 'audit.log', root)
        events = read_plan_events(project, plan_name, task_ids) if audit and audit.is_file() else []
        if kind != 'plan':
            events = [event for event in events if event.get('task') in task_ids]
        if kind == 'agent':
            events = [event for event in events if (agent == 'coder' and event['type'] == 'dispatch')
                      or (event['type'] == 'validate' and agent in event['validators'])]
            if not events:
                return None
        jobs = _jobs(root)
        records = [(job, _metadata(job, root)) for job in jobs]
        task_jobs = [(job, meta) for job, meta in records
                     if meta.get('task_plan') == plan_name and meta.get('task_id') in all_tasks]
        log = None
        if kind in ('task', 'agent'):
            job = next((job for job, meta in task_jobs if meta.get('task_id') == ref), None)
            if job:
                log = _tail(job, root)
                if log and kind == 'agent' and agent != 'coder':
                    log['text'] = _validator_text(log['text'], agent)
                    if not log['text']:
                        log = None
        else:
            parents = {meta.get('parent_job') for _, meta in task_jobs if _safe_name(meta.get('parent_job'))}
            for job, meta in records:
                if job.name not in parents and not (meta.get('plan_name') == plan_name or
                                                     (meta.get('task_plan') == plan_name and not meta.get('task_id'))):
                    continue
                log = _tail(job, root)
                if log:
                    log['text'] = _queue_text(log['text'], kind, ref)
                    if log['text'] is not None:
                        break
                    log = None
        title = f'{kind.capitalize()} {ref}' + (f' — {agent}' if kind == 'agent' else '')
        return _redact({'kind': kind, 'ref': ref, 'agent': agent, 'title': title, 'events': events,
                        'log': log, 'note': None if log else 'No matching log evidence was found.'})
    except (OSError, ValueError, TypeError, RuntimeError):
        return None
