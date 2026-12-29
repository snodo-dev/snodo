"""Tests for running recon records in the local liveness snapshot."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from snodo.infrastructure import (
    cloud_live_answers,
    cloud_live_specs,
    cloud_liveness,
    liveness_recons,
)
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.liveness_recons import collect_recons
from snodo.infrastructure.recon_progress import read_recon_progress


def _event(lane: int, model: str, kind: str, detail: dict | None = None,
           timestamp: str = "2026-12-29T00:00:00+00:00") -> str:
    return json.dumps({
        "timestamp": timestamp,
        "lane": lane,
        "agent": "agent",
        "model": model,
        "kind": kind,
        "detail": detail or {},
    })


def _write_recon(recon_dir: Path, query: str) -> None:
    recon_dir.mkdir(parents=True)
    (recon_dir / "state.json").write_text(json.dumps({
        "recon_id": "rec_live",
        "query": query,
        "paths": ["SECRET_SOURCE_PATH"],
        "agents": [["model-a"], ["model-b"]],
        "status": "running",
        "created_at": 1.0,
    }), encoding="utf-8")
    events = [
        _event(0, "model-a", "start", timestamp="2026-12-29T00:00:01+00:00"),
        _event(0, "model-a", "tool_turn", {"tools": [{
            "name": "read_file",
            "arguments": {"path": "SECRET_ARGUMENT_PATH"},
        }]}, timestamp="2026-12-29T00:00:02+00:00"),
        _event(0, "model-a", "finish", {"answer": "SECRET_ANSWER_TEXT"},
               timestamp="2026-12-29T00:00:03+00:00"),
        _event(1, "model-b", "failure", {"error": "SECRET_ERROR_TEXT"},
               timestamp="2026-12-29T00:00:04+00:00"),
    ]
    (recon_dir / "events.jsonl").write_text(
        "\n".join(events) + "\n", encoding="utf-8",
    )


def test_collect_recons_carries_agents_as_the_reader_returns_them(tmp_path: Path):
    recon_dir = tmp_path / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    now = (recon_dir / "state.json").stat().st_mtime + 1

    recons = collect_recons(tmp_path / "recons", now)

    assert len(recons) == 1
    recon = recons[0]
    assert recon["agents"] == read_recon_progress(recon_dir)
    assert recon["agent_count"] == 2
    assert recon["agents"][0] == {
        "lane": 0,
        "model": "model-a",
        "turns": 1,
        "last_event": "finish",
        "last_tool": "read_file",
        "last_activity_at": "2026-12-29T00:00:03+00:00",
    }
    assert recon["agents"][1]["last_event"] == "failure"


def test_recon_agents_never_carry_arguments_paths_answers_or_errors(tmp_path: Path):
    recon_dir = tmp_path / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    now = (recon_dir / "state.json").stat().st_mtime + 1

    recons = collect_recons(tmp_path / "recons", now)
    serialized = json.dumps(recons)

    for secret in (
        "SECRET_SOURCE_PATH",
        "SECRET_ARGUMENT_PATH",
        "SECRET_ERROR_TEXT",
        "SECRET_ANSWER_TEXT",
    ):
        assert secret not in serialized


def test_question_excerpt_stays_at_200_characters(tmp_path: Path):
    recon_dir = tmp_path / "recons" / "rec_live"
    _write_recon(recon_dir, "q" * 250)
    now = (recon_dir / "state.json").stat().st_mtime + 1

    recons = collect_recons(tmp_path / "recons", now)

    assert len(recons[0]["query"]) == 200


class _Response:
    def __init__(self, status_code: int = 200):
        self.status_code = status_code
        self.text = ""


class _Posts:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url: str, **kwargs):
        self.calls.append((url, json.loads(kwargs["content"])))
        return _Response(200)


_TEST_CONFIG = {
    "cloud": {
        "sync_enabled": True,
        "api_key": "sndo_live_testkey",
        "api_url": "https://api.snodo.test",
    },
}


def _write_results(recon_dir: Path, results: list[dict]) -> None:
    (recon_dir / "results.json").write_text(json.dumps(results), encoding="utf-8")


def _snapshot_for(root: Path) -> dict:
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    now = (recon_dir / "state.json").stat().st_mtime + 1
    return {
        "session_id": "sess_test_1",
        "project_id": "",
        "scope": "",
        "display_name": "project",
        "run_started_at": None,
        "plans": [],
        "tasks": [],
        "jobs": [],
        "task_status_counts": {},
        "job_status_counts": {},
        "last_event": None,
        "last_activity_at": None,
        "snapshot_at": "2026-12-29T00:00:00+00:00",
        "recons": collect_recons(root / ".snodo" / "recons", now),
    }


def _patch_snapshot_send(monkeypatch, tmp_path, lease, posts) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential",
        lambda *a, **k: ("secret", False),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_credentials.cloud_sync_enabled",
        lambda *a, **k: True,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_lease.get_admission_lease",
        lambda *a, **k: lease,
    )
    monkeypatch.setattr("snodo.infrastructure.cloud_sync.resolve_home", lambda: home)
    monkeypatch.setattr(cloud_liveness, "resolve_home", lambda: home)
    monkeypatch.setattr(cloud_live_specs, "resolve_home", lambda: home)
    monkeypatch.setattr(cloud_live_answers, "resolve_home", lambda: home)
    monkeypatch.setattr("httpx.post", posts)


def test_interface_14_attaches_hash_only_to_the_finished_agent(tmp_path, monkeypatch):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    answer = "SECRET_ANSWER_TEXT"
    _write_results(recon_dir, [{"lane": 0, "result": answer, "error": None}])
    snapshot = {"recons": collect_recons(root / ".snodo" / "recons", time.time())}
    calls = []

    def fake_upload(text, base_url, api_key, interface_version):
        calls.append((text, base_url, api_key, interface_version))
        return cloud_live_answers.answer_hash(text)

    monkeypatch.setattr(liveness_recons, "schedule_upload", fake_upload)
    prepared = liveness_recons.prepare_snapshot(
        snapshot, str(root), "https://live.test", "secret", 14,
    )

    agents = prepared["recons"][0]["agents"]
    assert agents[0]["answer_hash"] == hashlib.sha256(answer.encode()).hexdigest()
    assert "answer_hash" not in agents[1]
    assert calls == [(answer, "https://live.test", "secret", 14)]
    assert answer not in json.dumps(prepared)
    assert "answer_hash" not in snapshot["recons"][0]["agents"][0]


def test_exact_answer_is_uploaded_once_over_several_snapshots(tmp_path, monkeypatch):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    answer = "exact answer body"
    _write_results(recon_dir, [{"lane": 0, "result": answer, "error": None}])
    monkeypatch.setattr(cloud_live_answers, "resolve_home", lambda: tmp_path / "home")
    calls = []

    def put(url, **kwargs):
        calls.append((url, kwargs))
        return _Response(200)

    monkeypatch.setattr(cloud_live_answers.httpx, "put", put)
    digest = hashlib.sha256(answer.encode("utf-8")).hexdigest()
    now = (recon_dir / "state.json").stat().st_mtime + 1
    for _ in range(2):
        snapshot = {"recons": collect_recons(root / ".snodo" / "recons", now)}
        prepared = liveness_recons.prepare_snapshot(
            snapshot, str(root), "https://live.test", "secret", 14,
        )
        assert prepared["recons"][0]["agents"][0]["answer_hash"] == digest
        cloud_live_answers.wait_for_uploads(timeout=2)
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == f"https://live.test/v1/live/answers/{digest}"
    assert kwargs["content"] == answer.encode("utf-8")


def test_failed_agent_and_result_without_lane_get_no_hash(tmp_path, monkeypatch):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    _write_results(recon_dir, [
        {"lane": 0, "result": "text despite failure", "error": "failed"},
        {"result": "missing lane", "error": None},
        {"lane": 1, "result": "", "error": None},
    ])
    monkeypatch.setattr(
        liveness_recons, "schedule_upload",
        lambda *a, **k: pytest.fail("uploaded a failed or lane-less result"),
    )
    snapshot = {"recons": collect_recons(root / ".snodo" / "recons", time.time())}
    prepared = liveness_recons.prepare_snapshot(
        snapshot, str(root), "https://live.test", "secret", 14,
    )
    assert "answer_hash" not in json.dumps(prepared)


def test_slow_or_failing_upload_never_delays_or_fails_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    answer = "slow answer body"
    _write_results(recon_dir, [{"lane": 0, "result": answer, "error": None}])
    monkeypatch.setattr(cloud_live_answers, "resolve_home", lambda: tmp_path / "home")
    entered = threading.Event()
    release = threading.Event()

    def slow_fail(url, **kwargs):
        entered.set()
        release.wait(timeout=2)
        return _Response(500)

    monkeypatch.setattr(cloud_live_answers.httpx, "put", slow_fail)
    snapshot = {"recons": collect_recons(root / ".snodo" / "recons", time.time())}
    started = time.monotonic()
    prepared = liveness_recons.prepare_snapshot(
        snapshot, str(root), "https://live.test", "secret", 14,
    )
    assert time.monotonic() - started < 0.5
    digest = hashlib.sha256(answer.encode()).hexdigest()
    assert prepared["recons"][0]["agents"][0]["answer_hash"] == digest
    assert entered.wait(timeout=1)
    release.set()
    cloud_live_answers.wait_for_uploads(timeout=2)
    assert not cloud_live_answers.is_uploaded(digest)


@pytest.mark.parametrize("version", [13, 12, None])
def test_older_or_missing_version_reads_and_uploads_nothing(tmp_path, monkeypatch, version):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    _write_results(recon_dir, [{"lane": 0, "result": "SECRET_ANSWER", "error": None}])
    snapshot = {"recons": collect_recons(root / ".snodo" / "recons", time.time())}
    monkeypatch.setattr(
        liveness_recons, "_read_recon_results",
        lambda *a: pytest.fail("read recon results under an old lease"),
    )
    monkeypatch.setattr(
        liveness_recons, "schedule_upload",
        lambda *a: pytest.fail("uploaded under an old lease"),
    )
    prepared = liveness_recons.prepare_snapshot(
        snapshot, str(root), "https://live.test", "secret", version,
    )
    assert prepared == snapshot
    assert "answer_hash" not in json.dumps(prepared)


def test_version_14_post_snapshot_attaches_answer_hash(tmp_path, monkeypatch):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    answer = "SECRET_ANSWER_TEXT"
    _write_results(recon_dir, [{"lane": 0, "result": answer, "error": None}])
    snapshot = _snapshot_for(root)
    posts = _Posts()
    uploads = []

    def put(url, **kwargs):
        uploads.append((url, kwargs))
        return _Response(200)

    monkeypatch.setattr(cloud_live_answers.httpx, "put", put)
    lease = CloudLease("ls_v14", "tok", time.time() + 3600, interface_version=14)
    _patch_snapshot_send(monkeypatch, tmp_path, lease, posts)
    ok, _, _ = cloud_liveness._post_snapshot(
        snapshot, config=_TEST_CONFIG, project_root=str(root),
    )
    cloud_live_answers.wait_for_uploads(timeout=2)

    assert ok is True
    assert len(posts.calls) == 1
    body = posts.calls[0][1]
    agents = body["recons"][0]["agents"]
    digest = hashlib.sha256(answer.encode()).hexdigest()
    assert agents[0]["answer_hash"] == digest
    assert "answer_hash" not in agents[1]
    assert answer not in json.dumps(body)
    assert len(uploads) == 1
    assert uploads[0][0] == f"https://app.snodo.test/v1/live/answers/{digest}"


def test_version_13_post_snapshot_reads_and_uploads_nothing(tmp_path, monkeypatch):
    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    _write_results(recon_dir, [{"lane": 0, "result": "SECRET_ANSWER", "error": None}])
    snapshot = _snapshot_for(root)
    posts = _Posts()
    lease = CloudLease("ls_v13", "tok", time.time() + 3600, interface_version=13)
    _patch_snapshot_send(monkeypatch, tmp_path, lease, posts)
    monkeypatch.setattr(
        liveness_recons, "prepare_snapshot",
        lambda *a, **k: pytest.fail("read recon answers under version 13"),
    )
    monkeypatch.setattr(
        cloud_live_answers.httpx, "put",
        lambda *a, **k: pytest.fail("uploaded under version 13"),
    )
    ok, _, _ = cloud_liveness._post_snapshot(
        snapshot, config=_TEST_CONFIG, project_root=str(root),
    )
    assert ok is True
    assert len(posts.calls) == 1
    body = posts.calls[0][1]
    assert "agents" not in body["recons"][0]
    assert "answer_hash" not in json.dumps(body)


def test_mock_run_post_snapshot_reads_and_uploads_nothing(tmp_path, monkeypatch):
    from snodo.infrastructure.audit import AuditLog

    root = tmp_path / "project"
    recon_dir = root / ".snodo" / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    _write_results(recon_dir, [{"lane": 0, "result": "SECRET_ANSWER", "error": None}])
    AuditLog(str(root / ".snodo" / "audit.log")).append_event(
        "coder_usage",
        {"session_id": "sess_test_1", "usage": [{"coder": "mock"}]},
    )
    snapshot = _snapshot_for(root)
    posts = _Posts()
    lease = CloudLease("ls_mock", "tok", time.time() + 3600, interface_version=14)
    _patch_snapshot_send(monkeypatch, tmp_path, lease, posts)
    monkeypatch.setattr(
        liveness_recons, "prepare_snapshot",
        lambda *a, **k: pytest.fail("read recon answers in a mock run"),
    )
    monkeypatch.setattr(
        cloud_live_answers.httpx, "put",
        lambda *a, **k: pytest.fail("uploaded in a mock run"),
    )
    ok, _, _ = cloud_liveness._post_snapshot(
        snapshot, config=_TEST_CONFIG, project_root=str(root),
    )
    assert ok is True
    assert len(posts.calls) == 1
    body = posts.calls[0][1]
    assert "answer_hash" not in json.dumps(body)
    assert "SECRET_ANSWER" not in json.dumps(body)
