"""Subprocess spawning for background jobs.

FILE: snodo/jobs/runner.py

Builds the command line and spawns the wrapper process.
"""

import subprocess
import sys
from typing import List, Optional


def validate_base_branch(value: object) -> str:
    """Validate a base branch launch value before it reaches argv.

    The value is a branch name, the reserved word ``current``, or a commit
    sha. It must be a non-empty string without whitespace and cannot start
    with a dash, so it always travels as a single option value and is never
    mistaken for another option.
    """
    accepted = "a branch name, 'current', or a commit sha"
    if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
        raise ValueError(f"base_branch must be {accepted} without whitespace")
    if value.startswith("-"):
        raise ValueError(f"base_branch must be {accepted}; it cannot start with a dash")
    return value


def base_branch_from_arguments(arguments: dict) -> Optional[str]:
    """Return the validated optional ``base_branch`` launch argument."""
    value = arguments.get("base_branch")
    if value is None:
        return None
    return validate_base_branch(value)


def build_command(job_dir: str, task_args: dict) -> List[str]:
    """Construct command to run the wrapper process.

    Two shapes share one wrapper: a task job runs ``snodo run`` with the
    dispatched spec, while a plan-run job (``plan_name`` set) runs
    ``snodo plan run <name>``. A plan run is a job like any other — it is
    started, recorded and followed with the same machinery — so it travels
    the same wrapper rather than a second spawn path that could drift.

    Args:
        job_dir: Path to the job directory (.snodo/jobs/<job_id>/)
        task_args: Dict with description, protocol, model, mock, verbose,
            from_pr, retry (task jobs) or plan_name, wave (plan jobs)

    Returns:
        Command list suitable for subprocess.Popen
    """
    plan_name = task_args.get("plan_name")
    queue_run = task_args.get("queue_run")
    retry = task_args.get("retry")

    if queue_run:
        cmd = [sys.executable, "-u", "-m", "snodo.jobs.wrapper", job_dir, "queue", "run"]
        queues = task_args.get("queues")
        if queues:
            cmd.append(str(queues))
        if task_args.get("all"):
            cmd.append("--all")
        if task_args.get("non_blocking") is not None:
            cmd.append("--non-blocking" if task_args["non_blocking"] else "--blocking")
        if task_args.get("parallel_run") is not None:
            cmd.extend(["--parallel-run", str(task_args["parallel_run"])])
        if task_args.get("mock"):
            cmd.append("--mock")
    elif plan_name:
        cmd = [
            sys.executable, "-u", "-m", "snodo.jobs.wrapper", job_dir,
            "plan", "run", str(plan_name),
        ]
    else:
        cmd = [sys.executable, "-u", "-m", "snodo.jobs.wrapper", job_dir, "run"]

        desc = task_args.get("description", "")
        if desc and retry:
            # A description beside --retry is guidance added ON TOP of the
            # recorded spec, which is not what a resumed plan task means: the
            # plan layer dispatches the task's own spec as the authority for
            # the attempt. Say that with the flag that means it, so the two
            # layers cannot disagree about what the text is.
            cmd.extend(["--replace-spec", desc])
        elif desc:
            cmd.append(desc)

    protocol = task_args.get("protocol")
    if protocol:
        cmd.extend(["--protocol", protocol])

    base_branch = task_args.get("base_branch")
    if base_branch is not None:
        cmd.extend(["--base-branch", validate_base_branch(base_branch)])

    model = task_args.get("model")
    if model:
        cmd.extend(["--model", model])

    coder = task_args.get("coder")
    if coder:
        cmd.extend(["--coder", coder])

    mode = task_args.get("mode")
    if mode:
        cmd.extend(["--mode", mode])

    module_id = task_args.get("module_id")
    if module_id and not plan_name:
        cmd.extend(["--module", str(module_id)])

    if task_args.get("mock"):
        cmd.append("--mock")

    if task_args.get("verbose"):
        cmd.append("--verbose")

    if task_args.get("retain_worktree"):
        cmd.append("--retain-worktree")

    if task_args.get("no_isolation"):
        cmd.append("--no-isolation")

    if plan_name:
        wave = task_args.get("wave")
        if wave is not None:
            cmd.extend(["--wave", str(wave)])
        return cmd

    if retry:
        cmd.extend(["--retry", retry])

    if task_args.get("fresh_start"):
        cmd.append("--fresh-start")

    resume = task_args.get("resume")
    if resume:
        cmd.extend(["--resume", resume])

    from_pr = task_args.get("from_pr")
    if from_pr is not None:
        cmd.extend(["--from-pr", str(from_pr)])

    return cmd


def spawn_background(cmd: List[str], stdout_path: str, stderr_path: str, cwd: str) -> int:
    """Spawn a background process with output redirected to files.

    Uses start_new_session=True to detach from parent's process group.
    Closes parent's file handles after spawn.

    Args:
        cmd: Command to execute
        stdout_path: Path to stdout log file
        stderr_path: Path to stderr log file
        cwd: Working directory for the child process

    Returns:
        PID of the spawned process
    """
    stdout_f = open(stdout_path, "w")
    stderr_f = open(stderr_path, "w")

    # Preserve job context here: the wrapper is the dispatched job process and
    # needs its job identity while loading task state and initializing context.
    proc = subprocess.Popen(  # noqa: S603 - argv list (no shell) from build_command; task description/model are single argv elements, never interpreted
        cmd,
        stdout=stdout_f,
        stderr=stderr_f,
        cwd=cwd,
        start_new_session=True,
    )

    # Close parent's copies of the file handles
    stdout_f.close()
    stderr_f.close()

    return proc.pid
