"""Tests for the bounded calls list assembled from running job stores."""

import json
from datetime import datetime, timezone

from snodo.infrastructure.liveness_calls import collect_calls

NOW = 1_800_000_000.0
KEYS = {"id", "role", "model", "task_ref", "started_at"}


def _write_store(root, job_id, calls):
    job = root / ".snodo" / "jobs" / job_id
    job.mkdir(parents=True, exist_ok=True)
    (job / "inflight.json").write_text(json.dumps(calls), encoding="utf-8")


def _call(role, model, task_ref, started_at):
    return {"role": role, "model": model, "task_ref": task_ref,
            "started_at": started_at}


def test_running_jobs_contribute_and_settled_job_is_ignored(tmp_path):
    _write_store(tmp_path, "j_a", {
        "a_old": _call("coder", "m1", "1.1", NOW - 30),
        "a_new": _call("validator", "m2", "1.2", NOW - 10),
    })
    _write_store(tmp_path, "j_b", {
        "b_mid": _call("coder", "m3", "2.1", NOW - 20),
    })
    _write_store(tmp_path, "j_done", {
        "d_newest": _call("coder", "m4", "3.1", NOW - 5),
    })
    rows = [
        {"id": "j_a", "status": "running"},
        {"id": "j_b", "status": "running"},
        {"id": "j_done", "status": "completed"},
        {"id": "j_failed", "status": "errored"},
    ]
    calls = collect_calls(tmp_path, rows, now=NOW)
    assert [c["id"] for c in calls] == ["a_new", "b_mid", "a_old"]
    assert all(set(c) == KEYS for c in calls)
    assert calls[0]["role"] == "validator"
    assert calls[0]["model"] == "m2"
    assert calls[0]["task_ref"] == "1.2"
    parsed = datetime.fromisoformat(calls[0]["started_at"])
    assert parsed.tzinfo == timezone.utc
    assert parsed.timestamp() == NOW - 10


def test_task_refs_normalized_and_known_ids_preserved(tmp_path):
    raw_known = "6.1_fresh_cache_layer"
    _write_store(tmp_path, "j_a", {
        "fresh": _call("coder", "m", "3.1_usage_fresh_j_ab12cd34ef56", NOW - 3),
        "fix": _call("coder", "m", "3.2_usage_fix_2", NOW - 2),
        "known": _call("coder", "m", raw_known, NOW - 1),
    })
    calls = collect_calls(
        tmp_path, [{"id": "j_a", "status": "running"}],
        now=NOW, known_task_ids={raw_known},
    )
    by_id = {c["id"]: c for c in calls}
    assert by_id["fresh"]["task_ref"] == "3.1_usage"
    assert by_id["fix"]["task_ref"] == "3.2_usage"
    assert by_id["known"]["task_ref"] == raw_known


def test_caps_at_fifty_newest_first(tmp_path):
    _write_store(tmp_path, "j_big", {
        f"c{i:02d}": _call("coder", "m", "1.1", NOW - 100 + i)
        for i in range(60)
    })
    calls = collect_calls(
        tmp_path, [{"id": "j_big", "status": "running"}], now=NOW,
    )
    assert len(calls) == 50
    assert [c["id"] for c in calls] == [f"c{i:02d}" for i in range(59, 9, -1)]
    stamps = [datetime.fromisoformat(c["started_at"]).timestamp() for c in calls]
    assert stamps == sorted(stamps, reverse=True)


def test_duplicate_ids_dropped_keeping_newest(tmp_path):
    _write_store(tmp_path, "j_a", {
        "same": _call("coder", "m1", "1.1", NOW - 50),
    })
    _write_store(tmp_path, "j_b", {
        "same": _call("coder", "m2", "1.1", NOW - 5),
    })
    calls = collect_calls(tmp_path, [
        {"id": "j_a", "status": "running"},
        {"id": "j_b", "status": "running"},
    ], now=NOW)
    assert [c["id"] for c in calls] == ["same"]
    assert calls[0]["model"] == "m2"


def test_corrupt_store_and_bad_rows_are_skipped(tmp_path):
    bad = tmp_path / ".snodo" / "jobs" / "j_bad"
    bad.mkdir(parents=True)
    (bad / "inflight.json").write_text("{not json", encoding="utf-8")
    _write_store(tmp_path, "j_ok", {
        "ok": _call("coder", "m", "1.1", NOW - 1),
    })
    rows = [
        {"id": "j_bad", "status": "running"},
        {"id": "j_missing", "status": "running"},
        {"id": "../escape", "status": "running"},
        {"status": "running"},
        "not-a-row",
        {"id": "j_ok", "status": "running"},
    ]
    calls = collect_calls(tmp_path, rows, now=NOW)
    assert [c["id"] for c in calls] == ["ok"]
    assert collect_calls(tmp_path, None, now=NOW) == []
    assert collect_calls(None, rows, now=NOW) == []
