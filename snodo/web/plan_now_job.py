"""Read the latest job evidence for a running plan task."""

from pathlib import Path
import re

# These helpers share plan_stage's ordering, containment and redaction policies.
from snodo.web.plan_stage import _inside, _jobs, _metadata, _redact

_JOB_ID = re.compile(r'j_[0-9a-f]+\Z')
_LOG_BYTES = 16 * 1024


def _last_line(job, root):
    path = _inside(job / 'stdout.log', root)
    if path is None or not path.is_file():
        return ''
    try:
        with path.open('rb') as file:
            file.seek(0, 2)
            file.seek(max(0, file.tell() - _LOG_BYTES))
            text = file.read(_LOG_BYTES).decode('utf-8', errors='replace')
        lines = _redact(text).splitlines()
        return next((line[:200] for line in reversed(lines) if line.strip()), '')
    except OSError:
        return ''


def task_job(project_path, plan_name, task_id):
    """Return the newest matching job's details, or an empty dictionary."""
    try:
        root = (Path(project_path) / '.snodo').resolve(strict=True)
        jobs_dir = _inside(root / 'jobs', root)
        if jobs_dir is None:
            return {}
        for job in _jobs(root):
            # Only read actual job directories, not nested or escaped symlink targets.
            if job.parent != jobs_dir or not _JOB_ID.fullmatch(job.name):
                continue
            meta = _metadata(job, root)
            if meta.get('task_plan') == plan_name and meta.get('task_id') == task_id:
                return {
                    'job_id': job.name,
                    'model': meta.get('model') or '',
                    'parent_job': meta.get('parent_job') or '',
                    'last_line': _last_line(job, root),
                }
        return {}
    except Exception:
        # This view is best-effort even when project state is malformed or inaccessible.
        return {}
