"""Queue moves use process liveness after an interrupted run."""

import json
import os
import socket
import subprocess
import sys

import psutil
import pytest

from snodo.infrastructure.queue_store import QueueStore
from snodo.mcp.queue_handlers import QueueToolHandler
from snodo.mcp.server import MCPError


def _project_with_plan(root):
    (root / ".snodo").mkdir()
    plan_dir = root / ".snodo" / "plans" / "busy"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        "intent: test\nwaves:\n  - id: 1\n    tasks:\n      - 1.1_work\n"
    )
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {"1.1_work": "in_progress"},
    }))
    store = QueueStore(root)
    store.create_queue("other")
    store.add("busy")
    return store


def _write_task_process(root, pid, started_at, host):
    task_dir = root / ".snodo" / "tasks" / "1.1_work"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "status": "running",
        "pid": pid,
        "process_started_at": started_at,
        "process_host": host,
    }))


def _dead_process_pid():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def test_queue_move_allows_plan_after_crashed_run(tmp_path):
    store = _project_with_plan(tmp_path)
    _write_task_process(
        tmp_path, _dead_process_pid(), 1.0, socket.gethostname(),
    )
    handler = QueueToolHandler(str(tmp_path))

    result = handler.handle_queue_move({"plan": "busy", "queue": "other"})

    assert result["queue"] == "other"
    assert store.list_queues() == {"default": [], "other": ["busy"]}


def test_queue_move_still_refuses_live_plan(tmp_path):
    store = _project_with_plan(tmp_path)
    pid = os.getpid()
    _write_task_process(
        tmp_path, pid, psutil.Process(pid).create_time(), socket.gethostname(),
    )
    handler = QueueToolHandler(str(tmp_path))

    with pytest.raises(MCPError, match="Cannot move plan while it is running: busy"):
        handler.handle_queue_move({"plan": "busy", "queue": "other"})

    assert store.list_queues() == {"default": ["busy"], "other": []}
