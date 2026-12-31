"""Reading job summaries without re-opening unchanged files."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from snodo.infrastructure import job_summary
from snodo.infrastructure.job_summary import read_job_summary

ALL_KEYS = {
    "task_id",
    "retry_task_id",
    "plan_name",
    "task_plan",
    "queue_run",
    "queues",
    "task_job_type",
    "status",
    "created_at",
    "started_at",
    "completed_at",
    "exit_code",
    "job_type",
    "halt_type",
}


@pytest.fixture(autouse=True)
def _clear_cache():
    job_summary._cache.clear()
    yield
    job_summary._cache.clear()


def _write(path: Path, value) -> None:
    if isinstance(value, str):
        path.write_text(value, encoding="utf-8")
    else:
        path.write_text(json.dumps(value), encoding="utf-8")


def _job(tmp_path: Path, task=None, state=None) -> Path:
    job_dir = tmp_path / "j_1"
    job_dir.mkdir()
    if task is not None:
        _write(job_dir / "task.json", task)
    if state is not None:
        _write(job_dir / "state.json", state)
    return job_dir


def test_all_keys_come_from_both_files(tmp_path):
    job_dir = _job(
        tmp_path,
        task={
            "task_id": "1.1",
            "retry_task_id": "r1",
            "plan_name": "demo",
            "task_plan": "demo",
            "queue_run": "run-1",
            "queues": ["default"],
            "job_type": "task",
            "ignored": "large body",
        },
        state={
            "status": "completed",
            "created_at": "t0",
            "started_at": "t1",
            "completed_at": "t2",
            "exit_code": 0,
            "job_type": "state-job",
            "halt": {"halt_type": "done", "reason": "private"},
            "ignored": "large state",
        },
    )
    result = read_job_summary(job_dir)
    assert result == {
        "task_id": "1.1",
        "retry_task_id": "r1",
        "plan_name": "demo",
        "task_plan": "demo",
        "queue_run": "run-1",
        "queues": ["default"],
        "task_job_type": "task",
        "status": "completed",
        "created_at": "t0",
        "started_at": "t1",
        "completed_at": "t2",
        "exit_code": 0,
        "job_type": "state-job",
        "halt_type": "done",
    }
    assert set(result) == ALL_KEYS


def test_missing_values_are_none(tmp_path):
    job_dir = _job(tmp_path, task={}, state={})
    assert read_job_summary(job_dir) == {key: None for key in ALL_KEYS}


def test_halt_type_at_top_level_is_used(tmp_path):
    job_dir = _job(tmp_path, task={}, state={"halt_type": "blocked"})
    assert read_job_summary(job_dir)["halt_type"] == "blocked"


def test_second_read_opens_no_file(tmp_path, monkeypatch):
    job_dir = _job(tmp_path, task={"task_id": "1"}, state={"status": "ok"})

    opened = []
    real_open = open

    def counting_open(file, *args, **kwargs):
        opened.append(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", counting_open)
    assert read_job_summary(job_dir)["task_id"] == "1"
    assert len(opened) == 2
    assert read_job_summary(job_dir)["task_id"] == "1"
    assert len(opened) == 2


@pytest.mark.parametrize("name", ["task.json", "state.json"])
def test_change_of_either_file_same_size_is_read_again(tmp_path, name):
    task = {"task_id": "one"}
    state = {"status": "old"}
    job_dir = _job(tmp_path, task=task, state=state)
    assert read_job_summary(job_dir)["status"] == "old"

    path = job_dir / name
    stat = path.stat()
    if name == "task.json":
        _write(path, {"task_id": "two"})
    else:
        _write(path, {"status": "new"})
    assert path.stat().st_size == stat.st_size
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    result = read_job_summary(job_dir)
    if name == "task.json":
        assert result["task_id"] == "two"
    else:
        assert result["status"] == "new"


def test_replaced_file_is_read_again(tmp_path):
    job_dir = _job(tmp_path, task={"task_id": "old"}, state={})
    assert read_job_summary(job_dir)["task_id"] == "old"

    replacement = tmp_path / "replacement.json"
    _write(replacement, {"task_id": "new"})
    os.replace(replacement, job_dir / "task.json")
    assert read_job_summary(job_dir)["task_id"] == "new"


@pytest.mark.parametrize("name", ["task.json", "state.json"])
@pytest.mark.parametrize(
    "content",
    ["", "{broken", "[]", "null", '"text"', "\xff"],
)
def test_missing_or_broken_file_gives_none_and_is_not_kept(tmp_path, name, content):
    task = {"task_id": "1"}
    state = {"status": "ok"}
    job_dir = _job(tmp_path, task=task, state=state)
    path = job_dir / name
    if content == "\xff":
        path.write_bytes(b"\xff\xfe")
    else:
        _write(path, content)

    assert read_job_summary(job_dir) is None
    assert not job_summary._cache

    _write(path, task if name == "task.json" else state)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert read_job_summary(job_dir) is not None


@pytest.mark.parametrize("name", ["task.json", "state.json"])
def test_missing_file_gives_none_and_is_read_again_when_repaired(tmp_path, name):
    job_dir = _job(tmp_path, task={"task_id": "1"}, state={"status": "ok"})
    (job_dir / name).unlink()
    assert read_job_summary(job_dir) is None
    assert not job_summary._cache

    _write(
        job_dir / name,
        {"task_id": "1"} if name == "task.json" else {"status": "ok"},
    )
    assert read_job_summary(job_dir) is not None


def test_cache_is_bounded_and_evicts_oldest(tmp_path, monkeypatch):
    monkeypatch.setattr(job_summary, "MAX_CACHED_JOBS", 2)
    paths = []
    for index in range(3):
        job_dir = tmp_path / f"j_{index}"
        job_dir.mkdir()
        _write(job_dir / "task.json", {"task_id": str(index)})
        _write(job_dir / "state.json", {"status": "ok"})
        paths.append(job_dir)
        assert read_job_summary(job_dir)["task_id"] == str(index)
    assert len(job_summary._cache) == 2
    assert str(paths[0]) not in job_summary._cache


def test_caller_changes_do_not_reach_next_caller(tmp_path):
    job_dir = _job(
        tmp_path,
        task={"task_id": "1", "queues": ["a"]},
        state={"status": "ok"},
    )
    first = read_job_summary(job_dir)
    first["task_id"] = "changed"
    first["queues"].append("b")
    assert read_job_summary(job_dir)["task_id"] == "1"
    assert read_job_summary(job_dir)["queues"] == ["a"]


def test_file_changed_during_read_is_read_again_next_time(tmp_path, monkeypatch):
    job_dir = _job(tmp_path, task={"task_id": "one"}, state={"status": "old"})
    changed = False

    def changing_open(path, *args, **kwargs):
        nonlocal changed
        handle = real_open(path, *args, **kwargs)
        if not changed and str(path).endswith("task.json"):
            changed = True
            path_obj = Path(path)
            stat = path_obj.stat()
            data = handle.read()
            handle.close()
            path_obj.write_text(json.dumps({"task_id": "two"}), encoding="utf-8")
            os.utime(path_obj, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000))
            from io import BytesIO

            return BytesIO(data)
        return handle

    real_open = open
    monkeypatch.setattr("builtins.open", changing_open)
    assert read_job_summary(job_dir)["task_id"] == "one"
    assert not job_summary._cache
    monkeypatch.setattr("builtins.open", real_open)
    assert read_job_summary(job_dir)["task_id"] == "two"
