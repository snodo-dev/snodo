"""Old task records are settled when a run or the server starts."""

import json
import logging
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from snodo.cli.commands import serve_cmd
from snodo.infrastructure.settle_records import settle_finished_records
from snodo.jobs import wrapper


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _seed_project(root):
    """Seed one old record whose job ended and one whose job is still running."""
    old_job = root / ".snodo" / "jobs" / "j_old" / "state.json"
    running_job = root / ".snodo" / "jobs" / "j_running" / "state.json"
    old_task = root / ".snodo" / "tasks" / "t_old" / "state.json"
    running_task = root / ".snodo" / "tasks" / "t_running" / "state.json"
    _write_json(old_job, {"status": "completed", "completed_at": 100.0})
    _write_json(running_job, {"status": "running", "started_at": 1.0})
    _write_json(
        old_task,
        {"status": "running", "job_id": "j_old", "started_at": 1.0},
    )
    _write_json(
        running_task,
        {"status": "running", "job_id": "j_running", "started_at": 1.0},
    )
    return old_task, running_task


def _run_wrapper_job(root):
    current_job = root / ".snodo" / "jobs" / "j_current"
    _write_json(current_job / "state.json", {"status": "queued", "pid": None})
    proc = SimpleNamespace(returncode=0)
    with patch.object(sys, "argv", ["wrapper", str(current_job), "run", "task"]):
        with patch("snodo.jobs.wrapper.subprocess.run", return_value=proc) as run:
            with pytest.raises(SystemExit) as exc_info:
                wrapper.main()
    return exc_info.value.code, run


def test_background_run_settles_old_record_and_leaves_running_one(tmp_path):
    old_task, running_task = _seed_project(tmp_path)

    code, _ = _run_wrapper_job(tmp_path)

    assert code == 0
    assert _read_json(old_task)["status"] == "completed"
    assert _read_json(old_task)["completed_at"] == 100.0
    assert _read_json(running_task)["status"] == "running"
    assert "completed_at" not in _read_json(running_task)


def test_background_run_survives_settlement_error(tmp_path, monkeypatch, caplog):
    _seed_project(tmp_path)

    def fail(_root):
        raise RuntimeError("settlement exploded")

    monkeypatch.setattr(wrapper, "settle_finished_records", fail)
    caplog.set_level(logging.DEBUG, logger="snodo.jobs.wrapper")

    code, run = _run_wrapper_job(tmp_path)

    assert code == 0
    run.assert_called_once()
    assert _read_json(tmp_path / ".snodo" / "tasks" / "t_old" / "state.json")[
        "status"
    ] == "running"
    assert _read_json(
        tmp_path / ".snodo" / "jobs" / "j_current" / "state.json"
    )["status"] == "completed"
    assert any("settlement exploded" in record.getMessage() for record in caplog.records)


def _run_server(monkeypatch, root):
    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr(
        "snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp
    )
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: str(root))
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {})
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)
    args = SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="stdio", port=None
    )
    return serve_cmd._run_server(args, protocol), mcp


def test_serve_settles_old_record_and_leaves_running_one(tmp_path, monkeypatch):
    old_task, running_task = _seed_project(tmp_path)
    settled = threading.Event()

    def settle_and_signal(root):
        try:
            settle_finished_records(root)
        finally:
            settled.set()

    monkeypatch.setattr(serve_cmd, "settle_finished_records", settle_and_signal)

    result, mcp = _run_server(monkeypatch, tmp_path)
    assert settled.wait(5)

    assert result == 0
    mcp.run.assert_called_once()
    assert _read_json(old_task)["status"] == "completed"
    assert _read_json(old_task)["completed_at"] == 100.0
    assert _read_json(running_task)["status"] == "running"
    assert "completed_at" not in _read_json(running_task)


def test_serve_survives_settlement_error(tmp_path, monkeypatch, caplog):
    _seed_project(tmp_path)
    called = threading.Event()

    def fail(_root):
        called.set()
        raise RuntimeError("settlement exploded")

    monkeypatch.setattr(serve_cmd, "settle_finished_records", fail)
    caplog.set_level(logging.DEBUG, logger="snodo.jobs.wrapper")

    result, mcp = _run_server(monkeypatch, tmp_path)
    assert called.wait(5)

    assert result == 0
    mcp.run.assert_called_once()
    assert _read_json(tmp_path / ".snodo" / "tasks" / "t_old" / "state.json")[
        "status"
    ] == "running"
    assert any("settlement exploded" in record.getMessage() for record in caplog.records)
