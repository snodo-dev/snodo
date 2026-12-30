"""Tests for settling old running task records from finished jobs."""

import json
from pathlib import Path

from snodo.infrastructure import settle_records
from snodo.infrastructure.settle_records import settle_finished_records


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _task(root: Path, name: str, **state: object) -> Path:
    path = root / ".snodo" / "tasks" / name / "state.json"
    _write_json(path, state)
    return path


def _job(root: Path, job_id: str, **state: object) -> Path:
    path = root / ".snodo" / "jobs" / job_id / "state.json"
    _write_json(path, state)
    return path


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_settles_completed_failed_and_unmerged_jobs(tmp_path: Path) -> None:
    cases = {
        "t_done": ("completed", 100.0),
        "t_failed": ("failed", 200.5),
        "t_unmerged": ("unmerged", 300.25),
    }
    paths = {}
    for task_id, (status, end) in cases.items():
        job_id = f"j_{task_id}"
        _job(tmp_path, job_id, status=status, completed_at=end)
        paths[task_id] = _task(
            tmp_path,
            task_id,
            status="running",
            job_id=job_id,
            started_at=10.0,
            created_at=1.0,
            task_id=task_id,
            note="keep me",
        )

    assert settle_finished_records(tmp_path) == 3

    for task_id, (status, end) in cases.items():
        record = _read(paths[task_id])
        assert record["status"] == status
        assert record["completed_at"] == end
        assert record["job_id"] == f"j_{task_id}"
        assert record["started_at"] == 10.0
        assert record["created_at"] == 1.0
        assert record["task_id"] == task_id
        assert record["note"] == "keep me"


def test_leaves_unfinished_unknown_and_missing_jobs_alone(tmp_path: Path) -> None:
    _job(tmp_path, "j_running", status="running", started_at=1.0)
    _job(tmp_path, "j_cancelled", status="cancelled", completed_at=50.0)
    running = _task(
        tmp_path, "t_running", status="running", job_id="j_running", started_at=2.0
    )
    no_job = _task(tmp_path, "t_no_job", status="running", started_at=2.0)
    missing = _task(
        tmp_path, "t_missing", status="running", job_id="j_gone", started_at=2.0
    )
    cancelled = _task(
        tmp_path, "t_cancelled", status="running", job_id="j_cancelled", started_at=2.0
    )

    assert settle_finished_records(tmp_path) == 0
    assert _read(running)["status"] == "running"
    assert "completed_at" not in _read(running)
    assert _read(no_job)["status"] == "running"
    assert _read(missing)["status"] == "running"
    assert _read(cancelled)["status"] == "running"


def test_one_job_only_settles_records_that_started_before_it_ended(
    tmp_path: Path,
) -> None:
    _job(tmp_path, "j_shared", status="completed", completed_at=100.0)
    early = _task(
        tmp_path, "t_early", status="running", job_id="j_shared", started_at=99.0
    )
    same_time = _task(
        tmp_path, "t_same", status="running", job_id="j_shared", started_at=100.0
    )
    late = _task(
        tmp_path, "t_late", status="running", job_id="j_shared", started_at=101.0
    )

    assert settle_finished_records(tmp_path) == 1
    assert _read(early)["status"] == "completed"
    assert _read(early)["completed_at"] == 100.0
    assert _read(same_time)["status"] == "running"
    assert _read(late)["status"] == "running"


def test_broken_record_between_good_ones_does_not_stop_the_scan(tmp_path: Path) -> None:
    _job(tmp_path, "j_done", status="completed", completed_at=50.0)
    first = _task(tmp_path, "a_good", status="running", job_id="j_done", started_at=1.0)
    broken = tmp_path / ".snodo" / "tasks" / "b_broken" / "state.json"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{not json", encoding="utf-8")
    second = _task(
        tmp_path, "c_good", status="running", job_id="j_done", started_at=2.0
    )

    assert settle_finished_records(tmp_path) == 2
    assert _read(first)["status"] == "completed"
    assert _read(second)["status"] == "completed"
    assert broken.read_text(encoding="utf-8") == "{not json"


def test_record_finished_meanwhile_keeps_newer_content(
    tmp_path: Path, monkeypatch
) -> None:
    _job(tmp_path, "j_done", status="completed", completed_at=50.0)
    path = _task(tmp_path, "t_race", status="running", job_id="j_done", started_at=1.0)
    real_update = settle_records.atomic_update_json

    def update_after_another_writer(task_dir, filename, updater, strict=False):
        newer = {
            "status": "completed",
            "completed_at": 999.0,
            "job_id": "j_done",
            "started_at": 1.0,
            "completed_by": "operator",
        }
        _write_json(Path(task_dir) / filename, newer)
        return real_update(task_dir, filename, updater, strict=strict)

    monkeypatch.setattr(
        settle_records, "atomic_update_json", update_after_another_writer
    )

    assert settle_finished_records(tmp_path) == 0
    assert _read(path) == {
        "status": "completed",
        "completed_at": 999.0,
        "job_id": "j_done",
        "started_at": 1.0,
        "completed_by": "operator",
    }


def test_second_call_changes_nothing(tmp_path: Path) -> None:
    _job(tmp_path, "j_done", status="failed", completed_at=50.0)
    _job(tmp_path, "j_running", status="running", started_at=1.0)
    done = _task(tmp_path, "t_done", status="running", job_id="j_done", started_at=1.0)
    still = _task(
        tmp_path, "t_still", status="running", job_id="j_running", started_at=1.0
    )
    _task(tmp_path, "t_no_job", status="running", started_at=1.0)

    assert settle_finished_records(tmp_path) == 1
    before = {
        path.parent.name: path.read_bytes()
        for path in (tmp_path / ".snodo" / "tasks").glob("*/state.json")
    }

    assert settle_finished_records(tmp_path) == 0
    after = {
        path.parent.name: path.read_bytes()
        for path in (tmp_path / ".snodo" / "tasks").glob("*/state.json")
    }
    assert after == before
    assert _read(done)["status"] == "failed"
    assert _read(still)["status"] == "running"
