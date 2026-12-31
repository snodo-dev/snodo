"""A failed or abandoned model call leaves the live view.

FILE: tests/infrastructure/test_failed_call_leaves.py

A call is entered in ``log_pre_api_call`` and taken out in ``_end_inflight``.
These tests exercise real LiteLLM completions against local servers: a
connection nobody answers, a server error, a validator timeout whose answer
arrives later, and two concurrent calls where only one fails.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import litellm
import pytest

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.infrastructure.inflight_calls import read_calls
from snodo.infrastructure.usage_tracker import register_usage_tracker
from snodo.validators.llm_validator import LLMValidator


class _ModelServer:
    """A small OpenAI-compatible server with path-specific behaviour."""

    def __init__(self, path_behaviours=None, delay=0.0, statuses=None):
        self._path_behaviours = dict(path_behaviours or {})
        self._delay = delay
        self._statuses = list(statuses or [])
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length:
                    self.rfile.read(length)
                behaviour = None
                for marker, rule in owner._path_behaviours.items():
                    if marker in self.path:
                        behaviour = rule
                        break
                if behaviour is not None:
                    status, delay = behaviour
                else:
                    with owner._lock:
                        status = owner._statuses.pop(0) if owner._statuses else 200
                    delay = owner._delay
                if delay:
                    time.sleep(delay)
                if status >= 400:
                    payload = {
                        "error": {
                            "message": "provider failure",
                            "type": "server_error",
                            "code": str(status),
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
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )

    @property
    def root(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def api_base(self) -> str:
        return f"{self.root}/v1"

    def __enter__(self) -> "_ModelServer":
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def isolated_litellm_logging(monkeypatch):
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


def _setup_job(tmp_path: Path, monkeypatch, job_id: str) -> Path:
    job_dir = tmp_path / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(
        json.dumps({"job_id": job_id, "usage": []}), encoding="utf-8"
    )
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    return job_dir


def _usage(job_dir: Path) -> list[dict]:
    state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
    return state.get("usage", [])


def _wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate(), "timed out waiting for the call to finish"


def _completion(api_base: str, job_id: str, role: str, task_id: str):
    return litellm.completion(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "hello"}],
        api_base=api_base,
        api_key="test-key",
        num_retries=0,
        metadata={"job_id": job_id, "task_id": task_id, "role": role},
    )


def test_connection_that_nobody_answers_leaves_no_running_call(
    tmp_path, monkeypatch, restore_litellm_callbacks, isolated_litellm_logging
):
    job_id = "j_failed_call_connection"
    job_dir = _setup_job(tmp_path, monkeypatch, job_id)
    monkeypatch.setattr(litellm, "num_retries", 3, raising=False)
    register_usage_tracker(litellm)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    with pytest.raises(Exception):
        _completion(
            f"http://127.0.0.1:{port}/v1",
            job_id,
            "validator:adr",
            "1.1_task",
        )

    _wait_for(lambda: len(_usage(job_dir)) == 1 and not read_calls(job_dir))
    assert read_calls(job_dir) == []
    assert _usage(job_dir)[0]["outcome"] == "error"


def test_server_error_leaves_no_running_call(
    tmp_path, monkeypatch, restore_litellm_callbacks, isolated_litellm_logging
):
    job_id = "j_failed_call_server_error"
    job_dir = _setup_job(tmp_path, monkeypatch, job_id)
    monkeypatch.setattr(litellm, "num_retries", 3, raising=False)
    register_usage_tracker(litellm)

    with _ModelServer(path_behaviours={"/error/": (500, 0.0)}) as server:
        with pytest.raises(Exception):
            _completion(
                f"{server.root}/error/v1",
                job_id,
                "validator:adr",
                "1.1_task",
            )

    _wait_for(lambda: len(_usage(job_dir)) == 1 and not read_calls(job_dir))
    assert read_calls(job_dir) == []
    assert _usage(job_dir)[0]["outcome"] == "error"


def test_timed_out_call_leaves_at_once_and_late_answer_does_not_reenter(
    tmp_path, monkeypatch, restore_litellm_callbacks, isolated_litellm_logging
):
    job_id = "j_failed_call_timeout"
    job_dir = _setup_job(tmp_path, monkeypatch, job_id)
    monkeypatch.setattr(litellm, "num_retries", 0, raising=False)
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema",
        lambda _model: False,
    )
    register_usage_tracker(litellm)

    with _ModelServer(delay=0.7) as server:
        def completion(**kwargs):
            kwargs.pop("_configured_model", None)
            kwargs.pop("timeout", None)
            return litellm.completion(
                model="gpt-4o-mini",
                api_base=server.api_base,
                api_key="test-key",
                **kwargs,
            )

        spec = Validator(
            validator_id="adr",
            validator_type="architecture",
            criteria=["Check the change"],
        )
        validator = LLMValidator(
            spec, completion, model="gpt-4o-mini", timeout_seconds=0.05
        )
        context = SimpleNamespace(
            task=Task(id="task-1", spec="Implement the change"),
            completion_fn=completion,
            model="gpt-4o-mini",
            job_id=job_id,
            task_id="1.1_task",
            timeout_seconds=0.05,
            phase="pre_execute",
        )

        result = validator.evaluate(context)

        assert result.error is True
        assert "timed out" in result.justification.lower()
        # The call was removed when the check gave up, while the worker still
        # waits for the provider.
        assert read_calls(job_dir) == []
        assert _usage(job_dir) == []

        # Its late answer still records the tokens it reported, but it never
        # re-enters the running list.
        _wait_for(lambda: len(_usage(job_dir)) == 1)
        assert _usage(job_dir)[0]["outcome"] == "success"
        assert _usage(job_dir)[0]["input_tokens"] == 5
        assert _usage(job_dir)[0]["output_tokens"] == 2
        assert read_calls(job_dir) == []


def test_two_calls_at_once_of_which_one_fails_stay_apart(
    tmp_path, monkeypatch, restore_litellm_callbacks, isolated_litellm_logging
):
    job_id = "j_failed_call_concurrent"
    job_dir = _setup_job(tmp_path, monkeypatch, job_id)
    monkeypatch.setattr(litellm, "num_retries", 0, raising=False)
    register_usage_tracker(litellm)

    with _ModelServer(
        path_behaviours={
            "/failing/": (500, 0.2),
            "/succeeding/": (200, 0.7),
        }
    ) as server:
        def call_failing():
            return _completion(
                f"{server.root}/failing/v1", job_id, "coder", "1.1_task"
            )

        def call_succeeding():
            return _completion(
                f"{server.root}/succeeding/v1",
                job_id,
                "validator:adr",
                "1.1_task",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            failing = pool.submit(call_failing)
            succeeding = pool.submit(call_succeeding)
            _wait_for(lambda: len(read_calls(job_dir)) == 2)

            with pytest.raises(Exception):
                failing.result(timeout=5)
            _wait_for(
                lambda: [c["role"] for c in read_calls(job_dir)]
                == ["validator:adr"]
            )

            succeeding.result(timeout=5)

    _wait_for(lambda: len(_usage(job_dir)) == 2 and not read_calls(job_dir))
    assert read_calls(job_dir) == []
    assert sorted(r["outcome"] for r in _usage(job_dir)) == ["error", "success"]
