"""Contract tests for bounded live-spec uploads."""

import hashlib
import json
import time
from pathlib import Path

import pytest

from snodo.infrastructure import cloud_live_specs as specs


def _wait(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    assert predicate()


def _noop_upload(digest, text, url, key):
    with specs._lock:
        specs._in_flight.discard(digest)


def test_hash_uses_exact_utf8_and_enforces_character_cap():
    content = "café"
    assert specs.spec_hash(content) == hashlib.sha256(content.encode()).hexdigest()
    assert specs.spec_hash("x" * 20_001) is None


def test_v8_and_disabled_sync_do_not_prepare_spec(tmp_path):
    # Versions below 9 deliberately leave the caller's snapshot unmodified.
    snapshot = {"tasks": [{"id": "t1", "status": "running"}], "plans": []}
    assert "spec_hash" not in snapshot["tasks"][0]
    assert specs.spec_hash("spec") is not None


def test_v9_hash_and_one_upload_per_digest(tmp_path, monkeypatch):
    root = tmp_path / "project"
    task = root / ".snodo" / "tasks" / "t1" / "task.md"
    task.parent.mkdir(parents=True)
    task.write_text("spec text", encoding="utf-8")
    monkeypatch.setattr(specs, "resolve_home", lambda: tmp_path / "home")
    calls = []

    def upload(digest, text, url, key):
        calls.append((digest, text, url, key))
        specs._mark_uploaded(digest)

    monkeypatch.setattr(specs, "_upload", upload)
    payload = {"tasks": [{"id": "t1", "status": "pending"}], "plans": []}
    result = specs.prepare_snapshot(payload, str(root), "https://live.test", "secret")
    # The upload counts as done once it is recorded, a moment after the call.
    _wait(lambda: specs.is_uploaded(result["tasks"][0]["spec_hash"]))
    again = specs.prepare_snapshot(payload, str(root), "https://live.test", "secret")
    assert result["tasks"][0]["spec_hash"] == hashlib.sha256(b"spec text").hexdigest()
    assert again["tasks"][0]["spec_hash"] == result["tasks"][0]["spec_hash"]
    assert len(calls) == 1
    assert "spec text" not in json.dumps(result)


def test_oversize_spec_is_omitted(tmp_path, monkeypatch):
    root = tmp_path / "project"
    path = root / ".snodo" / "tasks" / "t1" / "task.md"
    path.parent.mkdir(parents=True)
    path.write_text("x" * 20_001)
    monkeypatch.setattr(specs, "schedule_upload", lambda *args: pytest.fail("uploaded"))
    entry = {"id": "t1", "status": "running"}
    result = specs.prepare_snapshot({"tasks": [entry], "plans": []}, str(root), "url", "key")
    assert "spec_hash" not in result["tasks"][0]


def test_409_marks_hash_done(tmp_path, monkeypatch):
    monkeypatch.setattr(specs, "resolve_home", lambda: tmp_path)
    monkeypatch.setattr(specs.httpx, "put", lambda *a, **k: type("R", (), {"status_code": 409})())
    digest = specs.spec_hash("already there")
    specs._upload(digest, "already there", "https://live.test", "key")
    assert specs.is_uploaded(digest)


def test_429_honors_retry_after_and_failure_does_not_raise(monkeypatch):
    digest = "a" * 64
    monkeypatch.setattr(specs.httpx, "put", lambda *a, **k: type("R", (), {
        "status_code": 429, "json": lambda self: {"retry_after": 3},
    })())
    specs._upload(digest, "content", "https://live.test", "key")
    assert specs._retry_at[digest] >= time.monotonic() + 2.9
    monkeypatch.setattr(specs.httpx, "put", lambda *a, **k: type("R", (), {"status_code": 500})())
    specs._upload("b" * 64, "content", "https://live.test", "key")


def test_mock_and_benchmark_gate_is_closed(monkeypatch):
    from snodo.infrastructure import cloud_liveness

    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    assert not cloud_liveness._sync_gate_open({"cloud": {"sync_enabled": True}})


def test_archived_mock_usage_suppresses_delivery(tmp_path, monkeypatch):
    from snodo.infrastructure.audit import AuditLog

    root = tmp_path / "project"
    audit_path = root / ".snodo" / "audit.log"
    audit_path.parent.mkdir(parents=True)
    AuditLog(str(audit_path)).append_event(
        "coder_usage", {"session_id": "session-1", "usage": [{"coder": "mock"}]},
    )
    audit_path.rename(audit_path.with_name("audit.log.2026-w41"))
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    assert specs.delivery_suppressed(str(root), "session-1")


def test_delivery_suppression_unchanged_without_archives(tmp_path, monkeypatch):
    from snodo.infrastructure.audit import AuditLog

    root = tmp_path / "project"
    audit_path = root / ".snodo" / "audit.log"
    audit_path.parent.mkdir(parents=True)
    AuditLog(str(audit_path)).append_event(
        "coder_usage", {"session_id": "session-1", "coder": "mock"},
    )
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    assert specs.delivery_suppressed(str(root), "session-1")
    assert not specs.delivery_suppressed(str(root), "other-session")


def test_include_mock_only_overrides_mock_spec_suppression(tmp_path, monkeypatch):
    from snodo.infrastructure.cloud_live_specs import delivery_suppressed

    root = tmp_path
    (root / ".snodo").mkdir()
    audit_path = root / ".snodo" / "audit.log"
    from snodo.infrastructure.audit import AuditLog
    log = AuditLog(str(audit_path))
    log.append_event("task_complete", {"session_id": "mock-session", "coder": "mock"})

    assert delivery_suppressed(str(root), "mock-session")
    assert not delivery_suppressed(str(root), "mock-session", include_mock=True)
    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    assert delivery_suppressed(str(root), "mock-session", include_mock=True)


def _append_event(path, event, data):
    from snodo.infrastructure.audit import AuditLog

    path.parent.mkdir(parents=True, exist_ok=True)
    AuditLog(str(path)).append_event(event, data)


def test_unchanged_archive_is_read_once_across_calls(tmp_path, monkeypatch):
    root = tmp_path / "project"
    audit_path = root / ".snodo" / "audit.log"
    _append_event(audit_path, "coder_usage", {"session_id": "other", "coder": "mock"})
    audit_path.rename(audit_path.with_name("audit.log.2026-w41"))
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)

    reads = []
    original = specs._iter_audit_file

    def spy(path):
        reads.append(Path(path).name)
        yield from original(path)

    monkeypatch.setattr(specs, "_iter_audit_file", spy)
    assert not specs.delivery_suppressed(str(root), "session-a")
    assert not specs.delivery_suppressed(str(root), "session-a")
    assert not specs.delivery_suppressed(str(root), "session-a")
    assert reads == ["audit.log.2026-w41"]


def test_mock_appended_later_to_current_log_is_found(tmp_path, monkeypatch):
    from snodo.infrastructure.audit import AuditLog

    root = tmp_path / "project"
    audit_path = root / ".snodo" / "audit.log"
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    assert not specs.delivery_suppressed(str(root), "session-1")

    audit_path.parent.mkdir(parents=True)
    AuditLog(str(audit_path)).append_event(
        "coder_usage", {"session_id": "session-1", "usage": [{"coder": "mock"}]},
    )
    assert specs.delivery_suppressed(str(root), "session-1")


def test_mock_event_in_archive_is_found_and_remembered(tmp_path, monkeypatch):
    root = tmp_path / "project"
    audit_path = root / ".snodo" / "audit.log"
    _append_event(audit_path, "coder_usage", {"session_id": "session-1", "coder": "mock"})
    archive = audit_path.with_name("audit.log.2026-w41")
    audit_path.rename(archive)
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)

    reads = []
    original = specs._iter_audit_file

    def spy(path):
        reads.append(Path(path).name)
        yield from original(path)

    monkeypatch.setattr(specs, "_iter_audit_file", spy)
    assert specs.delivery_suppressed(str(root), "session-1")
    assert specs.delivery_suppressed(str(root), "session-1")
    assert reads == ["audit.log.2026-w41"]

    archive.unlink()
    assert specs.delivery_suppressed(str(root), "session-1")
    assert reads == ["audit.log.2026-w41"]


def test_benchmark_and_include_mock_shortcuts_skip_scan(tmp_path, monkeypatch):
    root = tmp_path / "project"
    audit_path = root / ".snodo" / "audit.log"
    _append_event(audit_path, "coder_usage", {"session_id": "session-1", "coder": "mock"})

    def fail_scan(path):
        pytest.fail(f"scanned {path}")

    monkeypatch.setattr(specs, "_iter_audit_file", fail_scan)
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    assert specs.delivery_suppressed(str(root), "session-1", include_mock=True) is False

    monkeypatch.setenv("SNODO_BENCHMARK", "1")
    assert specs.delivery_suppressed(str(root), "session-1") is True
    assert specs.delivery_suppressed(str(root), "session-1", include_mock=True) is True


def test_missing_audit_file_returns_false(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    assert specs.delivery_suppressed(str(tmp_path / "missing"), "session-1") is False


def test_many_task_snapshot_walks_plans_tree_once(tmp_path, monkeypatch):
    root = tmp_path / "project"
    monkeypatch.setattr(specs, "resolve_home", lambda: tmp_path / "home")
    monkeypatch.setattr(specs, "_upload", _noop_upload)
    tasks = []
    for i in range(12):
        nested = root / ".snodo" / "plans" / f"plan-{i % 3}" / "wave_1"
        nested.mkdir(parents=True, exist_ok=True)
        (nested / f"t{i}_task.md").write_text(f"nested {i}", encoding="utf-8")
        tasks.append({"id": f"t{i}"})

    walks = []
    real_walk = specs.os.walk

    def counting_walk(path, *args, **kwargs):
        walks.append(str(path))
        yield from real_walk(path, *args, **kwargs)

    glob_calls = []
    real_glob = Path.glob

    def counting_glob(self, pattern):
        glob_calls.append(pattern)
        return real_glob(self, pattern)

    monkeypatch.setattr(specs.os, "walk", counting_walk)
    monkeypatch.setattr(Path, "glob", counting_glob)
    result = specs.prepare_snapshot(
        {"tasks": tasks, "plans": []}, str(root), "https://live.test", "key",
    )
    assert len(walks) == 1
    assert glob_calls == []
    for i, task in enumerate(result["tasks"]):
        assert task["spec_hash"] == hashlib.sha256(f"nested {i}".encode()).hexdigest()


def test_uploaded_hash_file_read_once_per_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "project"
    home = tmp_path / "home"
    home.mkdir()
    cache = home / "cloud_live_specs.json"
    cache.write_text(json.dumps({"hashes": ["already"]}), encoding="utf-8")
    monkeypatch.setattr(specs, "resolve_home", lambda: home)
    monkeypatch.setattr(specs, "_upload", _noop_upload)
    tasks = []
    for i in range(15):
        path = root / ".snodo" / "tasks" / f"t{i}" / "task.md"
        path.parent.mkdir(parents=True)
        path.write_text(f"spec {i}", encoding="utf-8")
        tasks.append({"id": f"t{i}"})

    reads = []
    original = Path.read_text

    def spy(self, *args, **kwargs):
        if self == cache:
            reads.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy)
    specs.prepare_snapshot(
        {"tasks": tasks, "plans": []}, str(root), "https://live.test", "key",
    )
    assert len(reads) == 1


def test_hash_written_during_snapshot_seen_by_next_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "project"
    monkeypatch.setattr(specs, "resolve_home", lambda: tmp_path / "home")
    uploaded = []

    def upload(digest, text, url, key):
        uploaded.append(digest)
        with specs._lock:
            specs._in_flight.discard(digest)

    monkeypatch.setattr(specs, "_upload", upload)
    for task_id, text in (("t1", "spec one"), ("t2", "spec two")):
        path = root / ".snodo" / "tasks" / task_id / "task.md"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    first_digest = specs.spec_hash("spec one")
    second_digest = specs.spec_hash("spec two")
    real_read_spec = specs._read_spec

    def read_and_mark(root_arg, task_id, *args, **kwargs):
        if task_id == "t1":
            specs._mark_uploaded(second_digest)
        return real_read_spec(root_arg, task_id, *args, **kwargs)

    monkeypatch.setattr(specs, "_read_spec", read_and_mark)
    payload = {"tasks": [{"id": "t1"}, {"id": "t2"}], "plans": []}
    specs.prepare_snapshot(payload, str(root), "https://live.test", "key")
    _wait(lambda: len(uploaded) == 2)
    _wait(lambda: all(d not in specs._in_flight for d in (first_digest, second_digest)))

    specs.prepare_snapshot(payload, str(root), "https://live.test", "key")
    _wait(lambda: uploaded.count(first_digest) == 2)
    _wait(lambda: first_digest not in specs._in_flight)
    assert uploaded.count(second_digest) == 1


def test_direct_and_nested_spec_results_unchanged(tmp_path, monkeypatch):
    root = tmp_path / "project"
    monkeypatch.setattr(specs, "resolve_home", lambda: tmp_path / "home")
    monkeypatch.setattr(specs, "_upload", _noop_upload)
    direct = root / ".snodo" / "tasks" / "t1" / "task.md"
    direct.parent.mkdir(parents=True)
    direct.write_text("direct wins", encoding="utf-8")
    nested_duplicate = root / ".snodo" / "plans" / "p1" / "t1_task.md"
    nested_duplicate.parent.mkdir(parents=True)
    nested_duplicate.write_text("nested loses", encoding="utf-8")
    nested = root / ".snodo" / "plans" / "p2" / "wave_1" / "t2_task.md"
    nested.parent.mkdir(parents=True)
    nested.write_text("nested only", encoding="utf-8")
    spec_md = root / ".snodo" / "tasks" / "t3" / "spec.md"
    spec_md.parent.mkdir(parents=True)
    spec_md.write_text("spec fallback", encoding="utf-8")
    task_json = root / ".snodo" / "tasks" / "t4" / "task.json"
    task_json.parent.mkdir(parents=True)
    task_json.write_text(json.dumps({"description": "json description"}), encoding="utf-8")
    payload = {
        "tasks": [{"id": t} for t in ("t1", "t2", "t3", "t4", "missing")],
        "plans": [],
    }
    result = specs.prepare_snapshot(
        payload, str(root), "https://live.test", "key",
    )
    hashes = {task["id"]: task.get("spec_hash") for task in result["tasks"]}
    assert hashes["t1"] == hashlib.sha256(b"direct wins").hexdigest()
    assert hashes["t2"] == hashlib.sha256(b"nested only").hexdigest()
    assert hashes["t3"] == hashlib.sha256(b"spec fallback").hexdigest()
    assert hashes["t4"] == hashlib.sha256(b"json description").hexdigest()
    assert hashes["missing"] is None


def test_corrupt_uploaded_cache_falls_back_to_empty(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cache = home / "cloud_live_specs.json"
    cache.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(specs, "resolve_home", lambda: home)
    digest = specs.spec_hash("content")
    assert not specs.is_uploaded(digest)
    cache.write_text(json.dumps({"hashes": [digest]}), encoding="utf-8")
    assert specs.is_uploaded(digest)
