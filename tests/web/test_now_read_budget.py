"""Keep the Now route's job-record reads independent of the number of plans."""

from __future__ import annotations

import builtins
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from snodo.web.routes_now import build_now

NOW = 1_700_000_000
OLD = NOW - 3 * 86400


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _plan(root: Path, name: str, tasks: dict[str, str], stamp: int, *,
          waves: list[list[str]] | None = None) -> None:
    directory = root / ".snodo" / "plans" / name
    _write_json(directory / "status.json", {"tasks": tasks})
    wave_lines = "".join(
        f"  - id: wave-{index}\n    tasks: [{', '.join(wave)}]\n"
        for index, wave in enumerate(waves or [], 1)
    )
    (directory / "plan.yml").write_text(
        "intent: test\nwaves:\n" + wave_lines, encoding="utf-8",
    )
    os.utime(directory / "status.json", (stamp, stamp))


def _job(root: Path, job_id: str, task_id: str, status: str, stamp: int,
         plan: str | None = None) -> None:
    directory = root / ".snodo" / "jobs" / job_id
    task: dict[str, Any] = {"task_id": task_id}
    if plan is not None:
        task["plan_name"] = plan
    _write_json(directory / "task.json", task)
    _write_json(directory / "state.json", {"status": status, "started_at": stamp})


def _project(root: Path, old_plans: int) -> tuple[Path, int]:
    root.mkdir()
    for index in range(old_plans):
        _plan(root, f"old-plan-{index}", {f"old-task-{index}": "completed"}, OLD)
    _plan(root, "recent-plan", {"recent-task": "in_progress"}, NOW - 60,
          waves=[["recent-task"]])

    old_jobs = 24
    for index in range(old_jobs):
        _job(root, f"old-job-{index}", f"old-task-{index}", "completed",
             OLD, f"old-plan-{index % old_plans}")
    _job(root, "recent-job", "recent-task", "running", NOW - 60, "recent-plan")
    _job(root, "recent-outside-job", "recent-outside-task", "running", NOW - 30)
    return root, old_jobs + 2


def _count_job_opens(monkeypatch, project: Path, now: int) -> tuple[int, dict[str, Any]]:
    jobs_dir = project / ".snodo" / "jobs"
    opened: list[Path] = []
    inside = False
    original_builtin_open = builtins.open
    original_path_open = Path.open

    def is_job_record(value: object) -> bool:
        try:
            path = Path(value)  # type: ignore[arg-type]
        except TypeError:
            return False
        return jobs_dir in path.parents and path.name in {"state.json", "task.json"}

    def wrapper(original):
        def counted(file, *args, **kwargs):
            nonlocal inside
            record = not inside and is_job_record(file)
            if record:
                opened.append(Path(file))
                inside = True
            try:
                return original(file, *args, **kwargs)
            finally:
                if record:
                    inside = False
        return counted

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", wrapper(original_builtin_open))
        patch.setattr(Path, "open", wrapper(original_path_open))
        result = build_now([SimpleNamespace(name=project.name, path=project)], now)
    return len(opened), result


def test_build_now_job_reads_do_not_grow_with_plan_count(tmp_path: Path, monkeypatch) -> None:
    few, few_jobs = _project(tmp_path / "few", old_plans=2)
    many, many_jobs = _project(tmp_path / "many", old_plans=48)
    assert few_jobs == many_jobs

    few_opens, few_result = _count_job_opens(monkeypatch, few, NOW)
    many_opens, many_result = _count_job_opens(monkeypatch, many, NOW)

    assert few_opens == many_opens
    assert few_opens > 0
    assert few_opens <= 6 * few_jobs

    for result in (few_result, many_result):
        project = result["projects"][0]
        plans = {plan["name"]: plan for plan in project["plans"]}
        assert "recent-plan" in plans
        plan_jobs = [
            task["job"]["job_id"]
            for group in plans["recent-plan"]["wave_groups"]
            for task in group["tasks"]
            if task["job"]
        ]
        assert "recent-job" in plan_jobs
        assert [task["job"]["job_id"] for task in project["outside_plan"]] == ["recent-outside-job"]


def _count_plan_opens(
    monkeypatch, project: Path, now: int,
) -> tuple[int, dict[str, Any]]:
    plans_dir = project / ".snodo" / "plans"
    opened: list[Path] = []
    inside = False
    original_builtin_open = builtins.open
    original_path_open = Path.open

    def is_plan_file(value: object) -> bool:
        try:
            path = Path(value)  # type: ignore[arg-type]
        except TypeError:
            return False
        return plans_dir in path.parents and path.name == "plan.yml"

    def wrapper(original):
        def counted(file, *args, **kwargs):
            nonlocal inside
            record = not inside and is_plan_file(file)
            if record:
                opened.append(Path(file))
                inside = True
            try:
                return original(file, *args, **kwargs)
            finally:
                if record:
                    inside = False
        return counted

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", wrapper(original_builtin_open))
        patch.setattr(Path, "open", wrapper(original_path_open))
        result = build_now([SimpleNamespace(name=project.name, path=project)], now)
    return len(opened), result


def test_build_now_reads_each_plan_file_once_and_reuses_unchanged_plans(
    tmp_path: Path, monkeypatch,
) -> None:
    from snodo.infrastructure import plan_yaml

    plan_yaml._cache.clear()
    try:
        project, _ = _project(tmp_path / "project", old_plans=12)
        plan_count = 13

        first_opens, first_result = _count_plan_opens(monkeypatch, project, NOW)
        assert first_opens == plan_count
        assert first_result["counters"]["waves"] == 1

        second_opens, second_result = _count_plan_opens(monkeypatch, project, NOW)
        assert second_opens == 0
        assert second_result["counters"]["waves"] == 1

        recent_plan = project / ".snodo" / "plans" / "recent-plan"
        plan_file = recent_plan / "plan.yml"
        plan_file.write_text(
            "intent: changed\nwaves:\n"
            "  - id: wave-1\n    tasks: [recent-task]\n"
            "  - id: wave-2\n    tasks: [second-task]\n",
            encoding="utf-8",
        )
        stat = plan_file.stat()
        os.utime(plan_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

        changed_opens, changed_result = _count_plan_opens(monkeypatch, project, NOW)
        assert changed_opens == 1
        assert changed_result["counters"]["waves"] == 2

        _plan(project, "added-plan", {"added-task": "pending"}, NOW - 15,
              waves=[["added-task"]])
        added_opens, added_result = _count_plan_opens(monkeypatch, project, NOW)
        assert added_opens == 1
        added_names = {
            plan["name"]
            for plan in added_result["projects"][0]["plans"]
        }
        assert "added-plan" in added_names

        (recent_plan / "plan.yml").unlink()
        removed_opens, removed_result = _count_plan_opens(monkeypatch, project, NOW)
        assert removed_opens == 0
        plans = {
            plan["name"]: plan
            for plan in removed_result["projects"][0]["plans"]
        }
        assert plans["recent-plan"]["waves"] == 0
        assert plans["recent-plan"]["wave_groups"] == []
    finally:
        plan_yaml._cache.clear()


def test_build_now_opens_each_job_file_at_most_once_and_not_on_second_answer(
    tmp_path: Path, monkeypatch,
) -> None:
    from snodo.dashboard import providers
    from snodo.infrastructure import job_summary

    job_summary._cache.clear()
    providers._job_failures.clear()
    providers._failed_state_paths.clear()
    try:
        project, job_count = _project(tmp_path / "project", old_plans=2)

        first_opens, _ = _count_job_opens(monkeypatch, project, NOW)
        assert first_opens <= 2 * job_count

        second_opens, _ = _count_job_opens(monkeypatch, project, NOW)
        assert second_opens == 0
    finally:
        job_summary._cache.clear()
        providers._job_failures.clear()
        providers._failed_state_paths.clear()
