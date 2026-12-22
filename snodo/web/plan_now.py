"""Compose read-only details for currently running plan tasks."""

from snodo.web.plan_now_files import owned_files
from snodo.web.plan_now_job import task_job
from snodo.web.plan_now_source import coder_source


def running_now(project_path, plan_name, tasks):
    """Return Now card details for each running task in the plan."""
    result = {}
    for task_id, task in tasks.items():
        if task.get("status") not in {"in_progress", "running"}:
            continue
        job = task_job(project_path, plan_name, task_id)
        model = job.get("model") or ""
        result[task_id] = {
            "job_id": job.get("job_id") or "",
            "model": model,
            "source": coder_source(project_path, job.get("parent_job") or "", model) or "",
            "files": owned_files(project_path, plan_name, task_id),
            "last_line": job.get("last_line") or "",
        }
    return result
