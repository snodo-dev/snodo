"""Plan delivery agrees across plan_delivery, plans_delivery and plan detail."""

import json
import subprocess
from pathlib import Path

import yaml

from snodo.infrastructure.plan_branch_delivery import (
    IN_MAIN,
    NO_BRANCH,
    NOT_IN_MAIN,
    plan_delivery,
    plans_delivery,
)
from snodo.infrastructure.plan_detail import build_plan_detail


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def repository(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "Test")
    (path / "file").write_text("base")
    git(path, "add", "file")
    git(path, "commit", "-m", "base")
    return path


def add_plan(path: Path, name: str, *, branch: str | None = None, tasks=None) -> None:
    folder = path / ".snodo" / "plans" / name
    folder.mkdir(parents=True)
    (folder / "plan.yml").write_text(yaml.safe_dump({
        "name": name,
        "intent": "Test delivery",
        "waves": [{"id": 1, "tasks": ["1.1", "2.1"]}],
    }))
    status = {}
    if branch:
        status["integration"] = {"branch": branch, "base_branch": "main", "base_sha": None}
    if tasks is not None:
        status["tasks"] = tasks
    (folder / "status.json").write_text(json.dumps(status))


def assert_all_equal(path: Path, name: str, expected: str) -> None:
    assert plan_delivery(path, name) == expected
    assert plans_delivery(path)[name] == expected
    detail = build_plan_detail(path, name)
    assert detail is not None
    assert detail["delivery"] == expected


def test_contained_branch_with_only_blocked_and_pending_tasks_is_not_in_main(tmp_path: Path) -> None:
    path = repository(tmp_path)
    git(path, "branch", "plan/stopped")
    add_plan(path, "stopped", branch="plan/stopped", tasks={
        "1.1": {"status": "blocked"},
        "2.1": {"status": "pending"},
    })

    assert_all_equal(path, "stopped", NOT_IN_MAIN)


def test_contained_branch_with_completed_task_is_in_main(tmp_path: Path) -> None:
    path = repository(tmp_path)
    git(path, "branch", "plan/progress")
    add_plan(path, "progress", branch="plan/progress", tasks={
        "1.1": {"status": "blocked"},
        "2.1": {"status": "completed"},
    })

    assert_all_equal(path, "progress", IN_MAIN)


def test_done_is_not_a_completed_task_status(tmp_path: Path) -> None:
    path = repository(tmp_path)
    git(path, "branch", "plan/done")
    add_plan(path, "done", branch="plan/done", tasks={"1.1": "done"})

    assert_all_equal(path, "done", NOT_IN_MAIN)


def test_merged_plan_stays_in_main(tmp_path: Path) -> None:
    path = repository(tmp_path)
    git(path, "checkout", "-b", "plan/merged")
    (path / "file").write_text("merged")
    git(path, "commit", "-am", "merged")
    git(path, "checkout", "main")
    git(path, "merge", "--no-ff", "plan/merged", "-m", "merge")
    add_plan(path, "merged", branch="plan/merged", tasks={
        "1.1": {"status": "completed"},
        "2.1": {"status": "pending"},
    })

    assert_all_equal(path, "merged", IN_MAIN)


def test_plan_without_branch_stays_no_branch(tmp_path: Path) -> None:
    path = repository(tmp_path)
    add_plan(path, "no-branch", tasks={"1.1": {"status": "pending"}})

    assert_all_equal(path, "no-branch", NO_BRANCH)


def test_branch_without_tasks_and_unreadable_status_keep_current_answers(tmp_path: Path) -> None:
    path = repository(tmp_path)
    git(path, "branch", "plan/empty")
    add_plan(path, "empty", branch="plan/empty", tasks={})
    folder = path / ".snodo" / "plans" / "unreadable"
    folder.mkdir()
    (folder / "plan.yml").write_text(yaml.safe_dump({"name": "unreadable", "waves": []}))
    (folder / "status.json").write_text("not json")

    assert_all_equal(path, "empty", IN_MAIN)
    assert_all_equal(path, "unreadable", NO_BRANCH)
