"""Contract tests for content-addressed live recon answer uploads."""

import hashlib
import json
import logging
import threading
import time

import httpx
import pytest

from snodo.infrastructure import cloud_live_answers as answers
from snodo.infrastructure import cloud_live_specs as specs


class _Response:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _wait(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    assert predicate()


def test_below_interface_14_and_missing_version_do_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    calls = []
    monkeypatch.setattr(
        answers.httpx, "put",
        lambda *a, **k: calls.append((a, k)) or _Response(),
    )
    for version in (13, None):
        assert answers.schedule_upload("answer", "https://live.test", "key", version) is None
    assert calls == []
    assert not (tmp_path / "home" / "cloud_live_answers.json").exists()


def test_interface_14_uploads_once_at_answer_address(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(answers, "resolve_home", lambda: home)
    calls = []

    def put(url, **kwargs):
        calls.append((url, kwargs))
        return _Response(200)

    monkeypatch.setattr(answers.httpx, "put", put)
    digest = hashlib.sha256("answer body".encode()).hexdigest()
    assert answers.schedule_upload("answer body", "https://live.test/", "secret", 14) == digest
    answers.wait_for_uploads(timeout=2)
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == f"https://live.test/v1/live/answers/{digest}"
    assert kwargs["content"] == b"answer body"
    assert kwargs["headers"] == {
        "Authorization": "Bearer secret",
        "Content-Type": "text/plain; charset=utf-8",
    }
    cache = json.loads((home / "cloud_live_answers.json").read_text(encoding="utf-8"))
    assert cache["hashes"] == [digest]


def test_long_answer_is_cut_to_exact_limit_with_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    calls = []

    def put(url, **kwargs):
        calls.append((url, kwargs))
        return _Response(200)

    monkeypatch.setattr(answers.httpx, "put", put)
    raw = "é" * 64_001
    expected = "é" * (64_000 - len(answers.ANSWER_TRUNCATION_MARKER))
    expected += answers.ANSWER_TRUNCATION_MARKER
    assert len(expected) == 64_000
    digest = hashlib.sha256(expected.encode("utf-8")).hexdigest()
    assert answers.answer_hash(raw) == digest
    assert answers.schedule_upload(raw, "https://live.test", "key", 14) == digest
    answers.wait_for_uploads(timeout=2)
    assert len(calls) == 1
    assert calls[0][0] == f"https://live.test/v1/live/answers/{digest}"
    assert calls[0][1]["content"] == expected.encode("utf-8")


def test_empty_answer_uploads_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    monkeypatch.setattr(
        answers.httpx, "put", lambda *a, **k: pytest.fail("uploaded empty answer"),
    )
    assert answers.answer_hash("") is None
    assert answers.schedule_upload("", "https://live.test", "key", 14) is None
    assert not (tmp_path / "home" / "cloud_live_answers.json").exists()


def test_repeated_answer_uploads_once(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    calls = []

    def put(url, **kwargs):
        calls.append(url)
        return _Response(200)

    monkeypatch.setattr(answers.httpx, "put", put)
    first = answers.schedule_upload("same answer", "https://live.test", "key", 14)
    answers.wait_for_uploads(timeout=2)
    second = answers.schedule_upload("same answer", "https://live.test", "key", 14)
    answers.wait_for_uploads(timeout=2)
    assert first == second
    assert len(calls) == 1


def test_answer_and_spec_records_are_separate(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(answers, "resolve_home", lambda: home)
    monkeypatch.setattr(specs, "resolve_home", lambda: home)
    text = "shared text"
    digest = hashlib.sha256(text.encode()).hexdigest()
    specs._mark_uploaded(digest)
    assert specs.is_uploaded(digest)
    assert not answers.is_uploaded(digest)
    calls = []

    def put(url, **kwargs):
        calls.append(url)
        return _Response(200)

    monkeypatch.setattr(answers.httpx, "put", put)
    assert answers.schedule_upload(text, "https://live.test", "key", 14) == digest
    answers.wait_for_uploads(timeout=2)
    assert len(calls) == 1
    assert answers.is_uploaded(digest)
    assert (home / "cloud_live_answers.json").exists()
    assert (home / "cloud_live_specs.json").exists()


def test_failed_upload_is_retried_on_next_call(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    statuses = iter((500, 200))
    calls = []

    def put(url, **kwargs):
        calls.append(url)
        return _Response(next(statuses))

    monkeypatch.setattr(answers.httpx, "put", put)
    digest = answers.schedule_upload("retry me", "https://live.test", "key", 14)
    answers.wait_for_uploads(timeout=2)
    assert not answers.is_uploaded(digest)
    assert answers.schedule_upload("retry me", "https://live.test", "key", 14) == digest
    answers.wait_for_uploads(timeout=2)
    assert answers.is_uploaded(digest)
    assert len(calls) == 2


def test_429_delay_is_respected(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    digest = answers.answer_hash("content")
    monkeypatch.setattr(
        answers.httpx, "put",
        lambda *a, **k: _Response(429, {"retry_after": 3}),
    )
    answers._upload(digest, "content", "https://live.test", "key")
    assert answers._retry_at[digest] >= time.monotonic() + 2.9
    calls = []

    def fail_if_called(*args, **kwargs):
        calls.append(args)
        return _Response(200)

    monkeypatch.setattr(answers.httpx, "put", fail_if_called)
    assert answers.schedule_upload("content", "https://live.test", "key", 14) == digest
    answers.wait_for_uploads(timeout=2)
    assert calls == []
    answers._retry_at.pop(digest, None)


def test_wait_for_uploads_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    release = threading.Event()
    entered = threading.Event()

    def blocked(digest, text, base_url, key):
        entered.set()
        release.wait(timeout=2)

    monkeypatch.setattr(answers, "_upload", blocked)
    assert answers.schedule_upload("blocked", "https://live.test", "key", 14)
    assert entered.wait(timeout=1)
    started = time.monotonic()
    answers.wait_for_uploads(timeout=0.05)
    elapsed = time.monotonic() - started
    assert elapsed >= 0.04
    assert elapsed < 0.5
    release.set()
    answers.wait_for_uploads(timeout=2)
    assert not answers._in_flight


def test_answer_failure_log_hides_credential_header_and_text(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(answers, "resolve_home", lambda: tmp_path / "home")
    secret = "top-secret-credential"
    text = "sensitive answer body"
    digest = "d" * 64

    def fail(url, **kwargs):
        raise httpx.HTTPError(
            f"request failed Authorization: Bearer {secret} body={text}",
        )

    monkeypatch.setattr(answers.httpx, "put", fail)
    with caplog.at_level(logging.WARNING):
        answers._upload(digest, text, "https://live.test", secret)
    logged = caplog.text
    assert "https://live.test/v1/live/answers/" + digest in logged
    assert "HTTPError" in logged
    assert secret not in logged
    assert secret not in str(answers._retry_at)
    assert "Authorization" not in logged
    assert text not in logged


def test_spec_failure_log_hides_credential_header_and_text(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(specs, "resolve_home", lambda: tmp_path / "home")
    secret = "top-secret-credential"
    text = "sensitive spec body"
    digest = "e" * 64

    def fail(url, **kwargs):
        raise RuntimeError(
            f"request failed Authorization: Bearer {secret} body={text}",
        )

    monkeypatch.setattr(specs.httpx, "put", fail)
    with caplog.at_level(logging.WARNING):
        specs._upload(digest, text, "https://live.test", secret)
    logged = caplog.text
    assert "https://live.test/v1/live/specs/" + digest in logged
    assert "RuntimeError" in logged
    assert secret not in logged
    assert "Authorization" not in logged
    assert text not in logged
