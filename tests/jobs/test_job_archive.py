"""Tests for archiving and unarchiving jobs by explicit id.

FILE: tests/jobs/test_job_archive.py
"""

import json
import time
from pathlib import Path

import pytest
from snodo.jobs import JobError, JobManager


def _make_job(project: Path, job_id: str, status: str = "failed",
              created_at: float | None = None) -> Path:
    """Create a job directory on disk with the given state."""
    jobs_dir = project / ".snodo" / "jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    job_dir = jobs_dir / job_id
    job_dir.mkdir()
    state = {
        "status": status,
        "pid": None,
        "created_at": time.time() if created_at is None else created_at,
        "started_at": None,
        "completed_at": None,
        "exit_code": 1 if status == "failed" else 0,
    }
    (job_dir / "state.json").write_text(json.dumps(state))
    (job_dir / "task.json").write_text(json.dumps({"description": f"task {job_id}"}))
    return job_dir


def _make_archived_job(project: Path, job_id: str, archived_at: float) -> Path:
    """Create an archived job directory with the given archived_at stamp."""
    archive_dir = project / ".snodo" / "jobs_archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    entry = archive_dir / job_id
    entry.mkdir()
    state = {
        "status": "failed",
        "pid": None,
        "created_at": archived_at,
        "archived_at": archived_at,
        "started_at": None,
        "completed_at": None,
        "exit_code": 1,
    }
    (entry / "state.json").write_text(json.dumps(state))
    (entry / "task.json").write_text(json.dumps({"description": f"task {job_id}"}))
    return entry


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".snodo").mkdir()
    return tmp_path


@pytest.fixture
def manager(project: Path) -> JobManager:
    return JobManager(str(project))


class TestArchiveByJobId:
    def test_named_failed_job_moves_and_leaves_others(self, project, manager):
        failed = _make_job(project, "j_failed000001", "failed")
        other = _make_job(project, "j_other000002", "failed")

        archived = manager.archive_jobs(job_ids=["j_failed000001"])

        assert archived == ["j_failed000001"]
        assert not failed.exists()
        assert other.exists()
        moved = project / ".snodo" / "jobs_archive" / "j_failed000001"
        assert moved.is_dir()
        state = json.loads((moved / "state.json").read_text())
        assert isinstance(state.get("archived_at"), (int, float))

    def test_named_completed_job_is_archived(self, project, manager):
        _make_job(project, "j_completed001", "completed")

        archived = manager.archive_jobs(job_ids=["j_completed001"])

        assert archived == ["j_completed001"]
        assert (project / ".snodo" / "jobs_archive" / "j_completed001").is_dir()
        assert not (project / ".snodo" / "jobs" / "j_completed001").exists()

    def test_running_job_is_refused_and_stays(self, project, manager):
        running = _make_job(project, "j_running00001", "running")

        with pytest.raises(JobError, match="running"):
            manager.archive_jobs(job_ids=["j_running00001"])

        assert running.is_dir()
        assert not (project / ".snodo" / "jobs_archive" / "j_running00001").exists()

    def test_queued_job_is_refused_and_stays(self, project, manager):
        queued = _make_job(project, "j_queued000001", "queued")

        with pytest.raises(JobError, match="queued"):
            manager.archive_jobs(job_ids=["j_queued000001"])

        assert queued.is_dir()

    def test_unknown_id_archives_nothing(self, project, manager):
        known = _make_job(project, "j_known0000001", "failed")

        with pytest.raises(JobError, match="Job not found"):
            manager.archive_jobs(job_ids=["j_known0000001", "j_missing00001"])

        assert known.is_dir()
        assert not (project / ".snodo" / "jobs_archive").exists()

    def test_invalid_id_is_refused_before_path_use(self, project, manager):
        outside = project / "src"
        outside.mkdir()

        with pytest.raises(JobError, match="Invalid job ID"):
            manager.archive_jobs(job_ids=["../../src"])

        assert outside.is_dir()

    def test_already_archived_id_is_reported(self, project, manager):
        _make_job(project, "j_archived0001", "failed")
        manager.archive_jobs(job_ids=["j_archived0001"])

        with pytest.raises(JobError, match="already archived"):
            manager.archive_jobs(job_ids=["j_archived0001"])

    def test_no_ids_keeps_age_rule(self, project, manager):
        old = time.time() - 20 * 86400
        old_failed = _make_job(project, "j_old000000001", "failed", created_at=old)
        recent_failed = _make_job(project, "j_new000000001", "failed")

        archived = manager.archive_jobs(older_than_days=10)

        assert archived == ["j_old000000001"]
        assert not old_failed.exists()
        assert recent_failed.exists()

    def test_dry_run_lists_ids_without_moving(self, project, manager):
        _make_job(project, "j_dry000000001", "failed")

        listed = manager.archive_jobs(dry_run=True, job_ids=["j_dry000000001"])

        assert listed == ["j_dry000000001"]
        assert (project / ".snodo" / "jobs" / "j_dry000000001").is_dir()
        assert not (project / ".snodo" / "jobs_archive").exists()


class TestUnarchiveByJobId:
    def test_unarchive_by_id_restores_outside_days_window(self, project, manager):
        old_stamp = time.time() - 100 * 86400
        entry = _make_archived_job(project, "j_oldarch00001", archived_at=old_stamp)

        restored = manager.unarchive_jobs(within_days=12, job_ids=["j_oldarch00001"])

        assert restored == ["j_oldarch00001"]
        assert not entry.exists()
        restored_dir = project / ".snodo" / "jobs" / "j_oldarch00001"
        assert (restored_dir / "state.json").is_file()
        assert (restored_dir / "task.json").is_file()

    def test_unarchive_no_ids_keeps_days_window(self, project, manager):
        old_stamp = time.time() - 100 * 86400
        recent_stamp = time.time() - 86400
        old_entry = _make_archived_job(project, "j_oldarch00002", archived_at=old_stamp)
        recent_entry = _make_archived_job(project, "j_newarch00002", archived_at=recent_stamp)

        restored = manager.unarchive_jobs(within_days=12)

        assert restored == ["j_newarch00002"]
        assert old_entry.exists()
        assert not recent_entry.exists()
        assert (project / ".snodo" / "jobs" / "j_newarch00002").is_dir()

    def test_unarchive_dry_run_lists_without_moving(self, project, manager):
        entry = _make_archived_job(
            project, "j_dryarch00001", archived_at=time.time() - 100 * 86400
        )

        listed = manager.unarchive_jobs(dry_run=True, job_ids=["j_dryarch00001"])

        assert listed == ["j_dryarch00001"]
        assert entry.exists()
        assert not (project / ".snodo" / "jobs" / "j_dryarch00001").exists()

    def test_unarchive_unknown_id_reports_not_archived(self, project, manager):
        with pytest.raises(JobError, match="not archived"):
            manager.unarchive_jobs(job_ids=["j_missing00002"])
