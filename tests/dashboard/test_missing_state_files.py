"""Missing state files are normal; broken ones warn once until they recover."""

import json
import logging

from snodo.dashboard.providers import DashboardDataProvider, _read_object


def _records_for(caplog, path):
    return [r for r in caplog.records if str(path) in r.getMessage()]


def test_missing_status_and_state_files_do_not_warn(tmp_path, caplog):
    plan_dir = tmp_path / ".snodo" / "plans" / "chapter05"
    plan_dir.mkdir(parents=True)
    job_dir = tmp_path / ".snodo" / "jobs" / "job1"
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps({"task_id": "chapter05:1"}))
    provider = DashboardDataProvider(str(tmp_path))

    with caplog.at_level(logging.DEBUG, logger="snodo.dashboard.providers"):
        assert provider.get_tasks("") == []
        assert provider.get_jobs("") == []

    missing = [plan_dir / "status.json", job_dir / "state.json"]
    for path in missing:
        records = _records_for(caplog, path)
        assert records, f"expected a debug note for missing {path}"
        assert all(r.levelno == logging.DEBUG for r in records)


def test_broken_file_warns_once_until_it_recovers(tmp_path, caplog):
    path = tmp_path / "state.json"
    path.write_text("{")

    with caplog.at_level(logging.DEBUG, logger="snodo.dashboard.providers"):
        assert _read_object(path) is None
        assert _read_object(path) is None
        records = _records_for(caplog, path)
        warnings = [r for r in records if r.levelno == logging.WARNING]
        assert len(warnings) == 1

        path.write_text("{}")
        assert _read_object(path) == {}

        path.write_text("{")
        assert _read_object(path) is None

    warnings = [r for r in _records_for(caplog, path) if r.levelno == logging.WARNING]
    assert len(warnings) == 2
