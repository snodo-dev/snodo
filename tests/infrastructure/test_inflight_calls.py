"""Tests for the per-job inflight model call store."""

import json
import threading
import time
from datetime import datetime, timezone
import pytest

from snodo.infrastructure.inflight_calls import (
    MAX_AGE_SECONDS,
    begin_call,
    end_call,
    job_dir_for,
    read_calls,
    track_call,
)


def test_begin_then_read_shows_iso_utc_start(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    before = time.time()
    begin_call(job, "call-1", "coder", "gpt-test", "1.2_task")
    calls = read_calls(job)
    assert len(calls) == 1
    call = calls[0]
    assert call["id"] == "call-1"
    assert call["role"] == "coder"
    assert call["model"] == "gpt-test"
    assert call["task_ref"] == "1.2_task"
    parsed = datetime.fromisoformat(call["started_at"])
    assert parsed.tzinfo == timezone.utc
    assert before - 1 <= parsed.timestamp() <= time.time() + 1
    stored = json.loads((job / "inflight.json").read_text(encoding="utf-8"))
    assert set(stored["call-1"]) == {"role", "model", "task_ref", "started_at"}
    assert isinstance(stored["call-1"]["started_at"], (int, float))


def test_end_removes_call(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    begin_call(job, "call-1", "coder", "model", "task")
    begin_call(job, "call-2", "classifier", "model", "task")
    end_call(job, "call-1")
    assert [c["id"] for c in read_calls(job)] == ["call-2"]
    end_call(job, "call-2")
    end_call(job, "missing")
    assert read_calls(job) == []


def test_track_call_ends_on_normal_exit_and_raise(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    with track_call(job, "coder", "model", "task") as call_id:
        assert call_id
        assert [c["id"] for c in read_calls(job)] == [call_id]
    assert read_calls(job) == []
    with pytest.raises(RuntimeError, match="boom"):
        with track_call(job, "coder", "model", "task"):
            assert len(read_calls(job)) == 1
            raise RuntimeError("boom")
    assert read_calls(job) == []


def test_old_entries_are_skipped_and_pruned_on_begin(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    now = time.time()
    data = {
        "old": {"role": "coder", "model": "m", "task_ref": "t",
                "started_at": now - MAX_AGE_SECONDS - 5},
        "fresh": {"role": "coder", "model": "m", "task_ref": "t",
                  "started_at": now - 10},
        "bad": {"role": "coder", "model": "m", "task_ref": "t", "started_at": "soon"},
        "broken": "not-an-object",
    }
    (job / "inflight.json").write_text(json.dumps(data), encoding="utf-8")
    assert [c["id"] for c in read_calls(job, now=now)] == ["fresh"]
    begin_call(job, "new", "validator:1", "m", "t")
    stored = json.loads((job / "inflight.json").read_text(encoding="utf-8"))
    assert set(stored) == {"fresh", "new"}
    assert [c["id"] for c in read_calls(job)] == ["fresh", "new"]


def test_missing_or_malformed_file_reads_as_empty(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    assert read_calls(job) == []
    assert read_calls(job / "missing-dir") == []
    (job / "inflight.json").write_text("{invalid", encoding="utf-8")
    assert read_calls(job) == []
    (job / "inflight.json").write_text("[]", encoding="utf-8")
    assert read_calls(job) == []
    (job / "inflight.json").write_text(json.dumps({
        "dictless": "x",
        "nofields": {},
        "badtime": {"role": "a", "model": "b", "task_ref": "c",
                    "started_at": "yesterday"},
        "booltime": {"role": "a", "model": "b", "task_ref": "c",
                     "started_at": True},
        "future": {"role": "a", "model": "b", "task_ref": "c",
                   "started_at": time.time()},
    }), encoding="utf-8")
    assert [c["id"] for c in read_calls(job)] == ["future"]
    (job / "inflight.json").unlink()
    (job / "inflight.json").mkdir()
    assert read_calls(job) == []


def test_overlong_and_control_character_values_are_cleaned(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    begin_call(job, "id\x00", "co\x00d\ter\n" + "x" * 100,
               "m\x1bo" + "d" * 200, "t\r\n" + "r" * 200)
    calls = read_calls(job)
    assert len(calls) == 1
    call = calls[0]
    assert call["id"] == "id"
    assert len(call["role"]) == 64 and call["role"].startswith("coder")
    assert len(call["model"]) == 128 and call["model"].startswith("mod")
    assert len(call["task_ref"]) == 128 and call["task_ref"].startswith("t" + "r")
    assert all(ch.isprintable() for ch in call["role"] + call["model"] + call["task_ref"])
    stored = json.loads((job / "inflight.json").read_text(encoding="utf-8"))
    assert set(stored) == {"id"}
    assert set(stored["id"]) == {"role", "model", "task_ref", "started_at"}


def test_threads_begin_and_end_different_calls_leave_remainder(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    begin_call(job, "keep", "coder", "m", "t")
    barrier = threading.Barrier(3)
    errors = []

    def worker(call_id):
        try:
            barrier.wait(timeout=5)
            begin_call(job, call_id, "coder", "m", "t")
            barrier.wait(timeout=5)
            end_call(job, call_id)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(f"t{i}",)) for i in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait(timeout=5)
    barrier.wait(timeout=5)
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert not errors
    assert [c["id"] for c in read_calls(job)] == ["keep"]
    json.loads((job / "inflight.json").read_text(encoding="utf-8"))


def test_job_dir_for_resolves_existing_folder_only(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_PROJECT_ROOT", raising=False)
    assert job_dir_for("j_abc") is None
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    assert job_dir_for("") is None
    assert job_dir_for("j_missing") is None
    job = tmp_path / ".snodo" / "jobs" / "j_abc"
    job.mkdir(parents=True)
    assert job_dir_for("j_abc") == job
    for bad in ("../other", "..", ".", "a/b", "a\\b", "a..b"):
        assert job_dir_for(bad) is None
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / ".snodo" / "jobs" / "evil").symlink_to(outside, target_is_directory=True)
    assert job_dir_for("evil") is None
    monkeypatch.setenv("SNODO_PROJECT_ROOT", "/")
    assert job_dir_for("j_abc") is None


def test_failures_do_not_raise(tmp_path):
    not_a_dir = tmp_path / "file"
    not_a_dir.write_text("x", encoding="utf-8")
    begin_call(not_a_dir, "id", "coder", "m", "t")
    end_call(not_a_dir, "id")
    assert read_calls(not_a_dir) == []
