"""Tests for the fast, read-only 'now' liveness report."""

import json
import os
import time
from datetime import datetime
from pathlib import Path

from snodo.infrastructure.liveness_now_report import (
    MAX_REPORT_BYTES,
    NowReportBuilder,
    build_now_report,
)


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _write_job(root: Path, job_id: str, status: str, calls: dict | None = None) -> None:
    job = root / ".snodo" / "jobs" / job_id
    job.mkdir(parents=True, exist_ok=True)
    (job / "state.json").write_text(
        json.dumps({"status": status, "started_at": time.time() - 60}),
        encoding="utf-8",
    )
    if calls is not None:
        (job / "inflight.json").write_text(json.dumps(calls), encoding="utf-8")


def _call(role: str, model: str, task_ref: str, started_at: float) -> dict:
    return {
        "role": role,
        "model": model,
        "task_ref": task_ref,
        "started_at": started_at,
    }


def _event(lane: int, model: str, kind: str, detail: dict | None = None) -> str:
    return json.dumps({
        "timestamp": "2026-12-29T00:00:00+00:00",
        "lane": lane,
        "agent": "agent",
        "model": model,
        "kind": kind,
        "detail": detail or {},
    })


def _write_recon(root: Path, query: str, agents: list | None = None) -> Path:
    recon = root / ".snodo" / "recons" / "rec_live"
    recon.mkdir(parents=True, exist_ok=True)
    (recon / "state.json").write_text(json.dumps({
        "recon_id": "rec_live",
        "query": query,
        "paths": ["SECRET_SOURCE_PATH"],
        "status": "running",
        "pid": os.getpid(),
        "created_at": 1.0,
        "agents": agents or [["model-a"], ["model-b"], ["model-c"]],
    }), encoding="utf-8")
    return recon


def test_two_running_calls_in_one_job(tmp_path):
    now = time.time()
    _write_job(tmp_path, "j_run", "running", {
        "c_old": _call("coder", "model-a", "1.1", now - 30),
        "c_new": _call("validator", "model-b", "1.2", now - 10),
    })

    report = build_now_report("sess_test", tmp_path, now=now)

    assert set(report) == {
        "report", "session_id", "snapshot_at", "calls", "recons",
    }
    assert report["report"] == "now"
    assert report["session_id"] == "sess_test"
    assert datetime.fromisoformat(report["snapshot_at"])
    assert [call["id"] for call in report["calls"]] == ["c_new", "c_old"]
    assert all(set(call) == {
        "id", "role", "model", "task_ref", "started_at",
    } for call in report["calls"])
    assert report["calls"][0]["role"] == "validator"
    assert report["calls"][0]["model"] == "model-b"
    assert report["calls"][0]["task_ref"] == "1.2"
    assert report["recons"] == []


def test_running_recon_lists_only_agents_that_have_not_answered_or_failed(tmp_path):
    recon = _write_recon(tmp_path, "SECRET_QUESTION")
    events = [
        _event(0, "model-a", "start"),
        _event(0, "model-a", "tool_turn", {"tools": [{"name": "read_file"}]}),
        _event(0, "model-a", "finish", {"answer": "SECRET_ANSWER"}),
        _event(1, "model-b", "start"),
        _event(2, "model-c", "failure", {"error": "SECRET_ERROR"}),
    ]
    (recon / "events.jsonl").write_text(
        "\n".join(events) + "\n", encoding="utf-8",
    )

    report = build_now_report("sess_test", tmp_path)

    assert len(report["recons"]) == 1
    item = report["recons"][0]
    assert set(item) == {"id", "started_at", "agents"}
    assert item["id"] == "rec_live"
    assert item["agents"] == [{"lane": 1, "model": "model-b"}]
    as_json = json.dumps(report)
    for secret in (
        "SECRET_QUESTION", "SECRET_ANSWER", "SECRET_ERROR",
        "SECRET_SOURCE_PATH", "read_file",
    ):
        assert secret not in as_json
    assert "query" not in as_json


def test_running_recon_three_agents_one_answered_lists_two(tmp_path):
    recon = _write_recon(tmp_path, "SECRET_QUESTION")
    events = [
        _event(0, "model-a", "start"),
        _event(0, "model-a", "finish", {"answer": "SECRET_ANSWER"}),
        _event(1, "model-b", "start"),
        _event(2, "model-c", "start"),
    ]
    (recon / "events.jsonl").write_text(
        "\n".join(events) + "\n", encoding="utf-8",
    )

    report = build_now_report("sess_test", tmp_path)

    assert [agent["lane"] for agent in report["recons"][0]["agents"]] == [1, 2]


def test_nothing_running_has_two_empty_lists(tmp_path):
    _write_job(tmp_path, "j_done", "completed", {
        "old_call": _call("coder", "m", "1.1", time.time() - 10),
    })

    report = build_now_report("sess_test", tmp_path)

    assert report["calls"] == []
    assert report["recons"] == []
    assert report["report"] == "now"


def test_finished_job_is_read_once_across_three_builds(tmp_path, monkeypatch):
    _write_job(tmp_path, "j_done", "completed", {
        "old_call": _call("coder", "m", "1.1", time.time() - 10),
    })
    reads: list[Path] = []
    real_read_text = Path.read_text

    def counting_read_text(self, *args, **kwargs):
        if self.name == "state.json":
            reads.append(self)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    builder = NowReportBuilder()
    for _ in range(3):
        builder.build("sess_test", tmp_path)

    assert len(reads) == 1


def test_new_job_appears_between_two_builds(tmp_path):
    now = time.time()
    _write_job(tmp_path, "j_a", "running", {
        "a": _call("coder", "m", "1.1", now - 10),
    })
    builder = NowReportBuilder()
    first = builder.build("sess_test", tmp_path, now=now)
    assert [call["id"] for call in first["calls"]] == ["a"]

    _write_job(tmp_path, "j_b", "running", {
        "b": _call("coder", "m", "2.1", now - 5),
    })
    second = builder.build("sess_test", tmp_path, now=now + 1)
    assert [call["id"] for call in second["calls"]] == ["b", "a"]


def test_broken_state_file_is_passed_over(tmp_path):
    broken = tmp_path / ".snodo" / "jobs" / "j_bad" / "state.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{not json", encoding="utf-8")
    now = time.time()
    _write_job(tmp_path, "j_ok", "running", {
        "ok": _call("coder", "m", "1.1", now - 10),
    })

    report = build_now_report("sess_test", tmp_path, now=now)

    assert [call["id"] for call in report["calls"]] == ["ok"]


def test_fifty_long_calls_stay_under_the_byte_limit(tmp_path):
    now = time.time()
    calls = {
        f"call-{index:02d}-" + "i" * 100: _call(
            "r" * 64, "m" * 128, "t" * 128, now - index,
        )
        for index in range(50)
    }
    _write_job(tmp_path, "j_big", "running", calls)

    report = build_now_report("sess_test", tmp_path, now=now)
    encoded = json.dumps(report).encode("utf-8")

    assert len(encoded) <= MAX_REPORT_BYTES
    assert report["calls"]
    assert len(report["calls"]) < 50
    assert report["calls"][0]["id"].startswith("call-00-")


def test_finished_recon_is_read_once_across_three_builds(tmp_path, monkeypatch):
    recon = tmp_path / ".snodo" / "recons" / "rec_done"
    recon.mkdir(parents=True)
    (recon / "state.json").write_text(
        json.dumps({"recon_id": "rec_done", "status": "complete"}),
        encoding="utf-8",
    )
    reads: list[Path] = []
    real_read_text = Path.read_text

    def counting_read_text(self, *args, **kwargs):
        if self.name == "state.json" and "rec_done" in self.parts:
            reads.append(self)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    builder = NowReportBuilder()
    for _ in range(3):
        builder.build("sess_test", tmp_path)

    assert len(reads) == 1
