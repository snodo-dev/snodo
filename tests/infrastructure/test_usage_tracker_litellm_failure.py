"""The UsageTracker callback path through LiteLLM for failed and successful calls.

A local HTTP server stands in for the model provider. LiteLLM calls the
failure/success callbacks by keyword, so this test exercises the same wiring
that production uses instead of calling the tracker methods by position.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import litellm
import pytest

from snodo.infrastructure.inflight_calls import read_calls
from snodo.infrastructure.usage_tracker import UsageTracker, register_usage_tracker


class _ModelServer:
    """A tiny OpenAI-compatible server with a queued list of status codes."""

    def __init__(self, statuses: list[int]):
        self._statuses = list(statuses)
        self._lock = threading.Lock()
        self._requests = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length:
                    self.rfile.read(length)
                with owner._lock:
                    owner._requests += 1
                    status = (
                        owner._statuses.pop(0)
                        if owner._statuses
                        else 200
                    )
                if status == 429:
                    payload = {
                        "error": {
                            "message": "rate limit exceeded",
                            "type": "rate_limit_error",
                            "code": "rate_limit_exceeded",
                        }
                    }
                else:
                    payload = {
                        "id": "chatcmpl-test",
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": "gpt-4o-mini",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "ok"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 5,
                            "completion_tokens": 2,
                            "total_tokens": 7,
                        },
                    }
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )

    @property
    def api_base(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def __enter__(self) -> "_ModelServer":
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def isolated_litellm_logging(monkeypatch):
    """Give LiteLLM its own logging executor so this test leaves no thread."""
    import litellm.litellm_core_utils.litellm_logging as litellm_logging
    import litellm.utils as litellm_utils
    from litellm.litellm_core_utils import thread_pool_executor
    from litellm.litellm_core_utils.thread_pool_executor import (
        BoundedLoggingThreadPoolExecutor,
    )

    executor = BoundedLoggingThreadPoolExecutor(
        max_workers=4, max_pending_tasks=1000
    )
    monkeypatch.setattr(litellm_utils, "executor", executor, raising=False)
    monkeypatch.setattr(litellm_logging, "executor", executor)
    monkeypatch.setattr(thread_pool_executor, "executor", executor)
    yield executor
    executor.shutdown(wait=True)


@pytest.fixture
def restore_litellm_callbacks():
    """Start with clean callback lists and put LiteLLM's lists back afterwards."""
    names = (
        "callbacks",
        "success_callback",
        "failure_callback",
        "input_callback",
        "_async_success_callback",
        "_async_failure_callback",
        "_async_input_callback",
    )
    saved = {}
    for name in names:
        exists = hasattr(litellm, name)
        original = getattr(litellm, name, None)
        contents = list(original) if isinstance(original, list) else None
        saved[name] = (exists, original, contents)
    # An earlier import of the coder package may already have registered a
    # tracker on these process-global lists. Use a clean list so this test
    # observes exactly the tracker it registers.
    for name in ("success_callback", "failure_callback", "input_callback"):
        if isinstance(getattr(litellm, name, None), list):
            setattr(litellm, name, [])
    yield
    for name, (exists, original, contents) in saved.items():
        if not exists:
            if hasattr(litellm, name):
                delattr(litellm, name)
            continue
        if isinstance(original, list):
            original[:] = contents
        setattr(litellm, name, original)


def _setup_job(tmp_path: Path, job_id: str) -> Path:
    job_dir = tmp_path / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(
        json.dumps({"job_id": job_id, "usage": []}), encoding="utf-8"
    )
    return job_dir


def _usage(job_dir: Path) -> list[dict]:
    state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
    return state.get("usage", [])


def _wait_for(predicate, timeout: float = 5.0) -> None:
    """Poll until LiteLLM's logging threads have finished their work."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate(), "timed out waiting for LiteLLM's callbacks"


def _completion(server: _ModelServer, job_id: str, task_id: str):
    return litellm.completion(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "hello"}],
        api_base=server.api_base,
        api_key="test-key",
        num_retries=0,
        metadata={
            "job_id": job_id,
            "task_id": task_id,
            "role": "coder",
        },
    )


def test_litellm_calls_record_failure_and_success_and_clear_inflight(
    tmp_path, monkeypatch, restore_litellm_callbacks, isolated_litellm_logging
):
    job_id = "j_litellm_callback"
    task_id = "task_litellm_callback"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    monkeypatch.setattr(litellm, "num_retries", 0, raising=False)
    register_usage_tracker(litellm)

    with _ModelServer([429, 200, 429, 200, 200, 200]) as server:
        # A refused call is recorded as failed and no longer shown as running.
        with pytest.raises(litellm.RateLimitError):
            _completion(server, job_id, task_id)
        _wait_for(lambda: len(_usage(job_dir)) == 1 and not read_calls(job_dir))
        records = _usage(job_dir)
        assert read_calls(job_dir) == []
        assert records[0]["outcome"] == "error"
        assert records[0]["error_class"] == "RateLimitError"

        # A successful call is recorded as success and also leaves nothing running.
        _completion(server, job_id, task_id)
        _wait_for(lambda: len(_usage(job_dir)) == 2 and not read_calls(job_dir))
        records = _usage(job_dir)
        assert read_calls(job_dir) == []
        assert records[1]["outcome"] == "success"
        assert "error_class" not in records[1]

        # Several calls at once each record and all clear their inflight entries.
        def _call_or_error(_index):
            try:
                _completion(server, job_id, task_id)
                return "success"
            except litellm.RateLimitError:
                return "error"

        with ThreadPoolExecutor(max_workers=3) as pool:
            batch = list(pool.map(_call_or_error, range(3)))
        assert sorted(batch) == ["error", "success", "success"]
        _wait_for(lambda: len(_usage(job_dir)) == 5 and not read_calls(job_dir))
        records = _usage(job_dir)
        assert read_calls(job_dir) == []
        assert len(records) == 5
        concurrent = records[2:]
        assert sorted(r["outcome"] for r in concurrent) == [
            "error",
            "success",
            "success",
        ]
        assert [
            r.get("error_class")
            for r in concurrent
            if r["outcome"] == "error"
        ] == ["RateLimitError"]
        assert all(
            "error_class" not in r
            for r in concurrent
            if r["outcome"] == "success"
        )


def test_failure_event_uses_kwargs_exception_and_partial_response(
    tmp_path, monkeypatch
):
    job_id = "j_litellm_direct_failure"
    job_dir = _setup_job(tmp_path, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    tracker = UsageTracker()
    partial = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=2, completion_tokens=1)
    )
    error = RuntimeError("secret prompt details")
    tracker.log_failure_event(
        kwargs={
            "model": "gpt-4o-mini",
            "metadata": {
                "job_id": job_id,
                "task_id": "task_litellm_direct_failure",
                "role": "coder",
            },
            "exception": error,
        },
        response_obj=partial,
        start_time=1.0,
        end_time=1.5,
    )

    records = _usage(job_dir)
    assert len(records) == 1
    record = records[0]
    assert record["outcome"] == "error"
    assert record["error_class"] == "RuntimeError"
    assert record["input_tokens"] == 2
    assert record["output_tokens"] == 1
    assert "secret" not in json.dumps(record)
