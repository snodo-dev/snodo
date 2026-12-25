"""Tests for in-flight model calls on the liveness snapshot wire."""

import json
import os
import time
from unittest.mock import patch

from snodo.infrastructure import cloud_liveness
from snodo.infrastructure.liveness_join import JOIN_MIN_INTERFACE, wire_for_lease

CALL_KEYS = {"id", "role", "model", "task_ref", "started_at"}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _running_job(root, job_id="j_running"):
    _write(root / ".snodo" / "jobs" / job_id / "state.json", {
        "status": "running", "started_at": time.time() - 30,
    })


def _inflight(root, job_id, calls):
    _write(root / ".snodo" / "jobs" / job_id / "inflight.json", calls)


def _call(role, model, task_ref, started_at):
    return {
        "role": role,
        "model": model,
        "task_ref": task_ref,
        "started_at": started_at,
    }


def _snapshot(root, tmp_path):
    with patch.object(
        cloud_liveness, "resolve_home", lambda: tmp_path / "home",
    ):
        return cloud_liveness.build_liveness_snapshot("sess_calls", str(root))


def test_snapshot_lists_both_running_job_calls_with_exact_keys(tmp_path):
    root = tmp_path / "project"
    now = time.time()
    _running_job(root)
    _inflight(root, "j_running", {
        "call_old": _call("coder", "openai/gpt-5", "2.1", now - 20),
        "call_new": _call("validator:quality", "openai/gpt-5-mini", "2.2", now - 10),
    })

    snapshot = _snapshot(root, tmp_path)

    assert snapshot is not None
    calls = snapshot["calls"]
    assert [c["id"] for c in calls] == ["call_new", "call_old"]
    assert all(set(call) == CALL_KEYS for call in calls)
    by_id = {call["id"]: call for call in calls}
    assert by_id["call_old"]["role"] == "coder"
    assert by_id["call_old"]["model"] == "openai/gpt-5"
    assert by_id["call_old"]["task_ref"] == "2.1"
    assert by_id["call_new"]["role"] == "validator:quality"
    assert by_id["call_new"]["model"] == "openai/gpt-5-mini"
    assert by_id["call_new"]["task_ref"] == "2.2"
    assert all(isinstance(call["started_at"], str) for call in calls)


def test_no_in_flight_calls_produces_an_empty_list(tmp_path):
    root = tmp_path / "project"
    _running_job(root)

    snapshot = _snapshot(root, tmp_path)

    assert snapshot is not None
    assert snapshot["calls"] == []


def test_interface_12_keeps_calls_and_interface_11_removes_them(tmp_path):
    root = tmp_path / "project"
    now = time.time()
    _running_job(root)
    _inflight(root, "j_running", {
        "call_1": _call("coder", "m", "1.1", now - 1),
    })
    snapshot = _snapshot(root, tmp_path)
    assert snapshot is not None

    assert JOIN_MIN_INTERFACE == 12
    at_11 = wire_for_lease(snapshot, 11)
    at_12 = wire_for_lease(snapshot, 12)

    assert "calls" not in at_11
    assert at_12["calls"] == snapshot["calls"]
    assert len(at_12["calls"]) == 1
    assert set(at_12["calls"][0]) == CALL_KEYS


def test_settled_job_leftover_store_contributes_nothing(tmp_path):
    root = tmp_path / "project"
    now = time.time()
    _write(root / ".snodo" / "tasks" / "t_live" / "state.json", {
        "status": "running", "started_at": now - 30, "pid": os.getpid(),
    })
    _write(root / ".snodo" / "jobs" / "j_settled" / "state.json", {
        "status": "completed", "started_at": now - 60,
    })
    _inflight(root, "j_settled", {
        "stale_call": _call("coder", "m", "1.1", now - 5),
    })

    snapshot = _snapshot(root, tmp_path)

    assert snapshot is not None
    assert snapshot["calls"] == []
