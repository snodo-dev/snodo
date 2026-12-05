"""Shared Git-derived judgement for completed plan-wave delivery."""

import os


def judge_completed_plan_waves(project_root, plan_data, completed_waves, integration_branch):
    """Return completed wave IDs partitioned by whether their work reached base."""
    from snodo.tools.git import open_repo, resolve_base_branch

    delivered, undelivered = [], []
    try:
        with open_repo(str(project_root)) as repo:
            base_ref = resolve_base_branch(str(project_root))
            base_sha = repo.commit(base_ref).hexsha
            commits = list(repo.iter_commits(integration_branch)) if integration_branch else []
            for wave_id in completed_waves:
                wave = next((w for w in plan_data.get("waves", []) if str(w.get("id")) == wave_id), {})
                task_ids = [str(task) for task in wave.get("tasks", [])]
                own = [commit for commit in commits if any(task in commit.message for task in task_ids)]
                reached = bool(own) and all(
                    repo.git.merge_base(commit.hexsha, base_sha) == commit.hexsha
                    for commit in own
                )
                (delivered if reached else undelivered).append(wave_id)
    except Exception:
        undelivered.extend(wave for wave in completed_waves if wave not in undelivered)
    return delivered, undelivered


def completed_wave_delivery_message(project_root, plan_data, completed_waves, integration_branch):
    """Describe per-wave delivery, or queue-held delivery, for completed waves."""
    if os.environ.get("SNODO_QUEUE_INTEGRATION_BRANCH"):
        return "held on the integration branch until the queue succeeds"
    delivered, undelivered = judge_completed_plan_waves(
        project_root, plan_data, completed_waves, integration_branch,
    )
    return (
        f"delivered to the base branch: {', '.join(delivered) or 'none'}; "
        f"not delivered: {', '.join(undelivered) or 'none'}"
    )
