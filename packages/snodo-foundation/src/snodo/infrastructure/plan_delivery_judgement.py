"""Shared Git-derived judgement for completed plan-wave delivery."""

import os


def _reached_base(repo, commit_sha, base_sha):
    """Return whether *commit_sha* is already contained in the base commit."""
    return repo.git.merge_base(commit_sha, base_sha) == commit_sha


def judge_completed_plan_waves(project_root, plan_data, completed_waves, integration_branch):
    """Return completed wave IDs partitioned by delivery evidence.

    The result is ``(delivered, undelivered, undetermined)``. A wave is
    delivered when the whole integration branch is contained in the base, or
    when its commits (recognised by task ID) are all contained in the base.
    When the integration branch has unmerged work and a wave has no
    recognisable commits, Git cannot tell and the wave is undetermined.
    """
    from snodo.tools.git import open_repo, resolve_base_branch

    try:
        with open_repo(str(project_root)) as repo:
            base_ref = resolve_base_branch(str(project_root))
            base_sha = repo.commit(base_ref).hexsha
            if not integration_branch:
                return [], [], list(completed_waves)
            integration_sha = repo.commit(integration_branch).hexsha
            if _reached_base(repo, integration_sha, base_sha):
                return list(completed_waves), [], []

            commits = list(repo.iter_commits(integration_sha))
            delivered, undelivered, undetermined = [], [], []
            for wave_id in completed_waves:
                wave = next(
                    (w for w in plan_data.get("waves", []) if str(w.get("id")) == wave_id),
                    {},
                )
                task_ids = [str(task) for task in wave.get("tasks", [])]
                own = [
                    commit for commit in commits
                    if any(task in commit.message for task in task_ids)
                ]
                if not own:
                    undetermined.append(wave_id)
                elif all(_reached_base(repo, commit.hexsha, base_sha) for commit in own):
                    delivered.append(wave_id)
                else:
                    undelivered.append(wave_id)
            return delivered, undelivered, undetermined
    except Exception:
        return [], [], list(completed_waves)


def completed_wave_delivery_message(project_root, plan_data, completed_waves, integration_branch):
    """Describe per-wave delivery, or queue-held delivery, for completed waves."""
    if os.environ.get("SNODO_QUEUE_INTEGRATION_BRANCH"):
        return "held on the integration branch until the queue succeeds"
    delivered, undelivered, undetermined = judge_completed_plan_waves(
        project_root, plan_data, completed_waves, integration_branch,
    )
    message = (
        f"delivered to the base branch: {', '.join(delivered) or 'none'}; "
        f"not delivered: {', '.join(undelivered) or 'none'}"
    )
    if undetermined:
        message += f"; could not be determined: {', '.join(undetermined)}"
    return message
