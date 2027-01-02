"""The shared naming contract for disposable benchmark branches."""

import re


_PATTERN = re.compile(r"benchmark/([^/]+)/([^/]+)/([0-9a-f]{12})")


def benchmark_branch(plan: str, task: str, nonce: str) -> str:
    """Build a benchmark branch name from its plan, task, and random nonce."""
    branch = f"benchmark/{plan}/{task}/{nonce}"
    if not is_benchmark_branch(branch):
        raise ValueError("Invalid benchmark branch components")
    return branch


def is_benchmark_branch(branch: str, plan: str | None = None, task: str | None = None) -> bool:
    """Recognize complete benchmark names, optionally for a particular task."""
    match = _PATTERN.fullmatch(branch)
    return bool(match and (plan is None or match[1] == plan)
                and (task is None or match[2] == task))


def is_benchmark_job_branch(branch: str, plan: str, task: str) -> bool:
    """Match recorded job names, including legacy suffixes used by comparison."""
    prefix = f"benchmark/{plan}/{task}/"
    return branch.startswith(prefix) and "/" not in branch[len(prefix):]
