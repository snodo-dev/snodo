"""Tests for the dashboard chat proxy against a local stub opencode server."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import select
import socket
import threading
import time
from typing import Any

import pytest
from starlette.requests import Request

from snodo.web import chat_proxy


class _Recorder:
    """Thread-safe record of the stub server's requests and stream state."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.first_sent = threading.Event()
        self.second_gate = threading.Event()
        self.second_sent = threading.Event()
        self.upstream_closed = threading.Event()
        self.stop_events = threading.Event()

    def record(self, method: str, path: str, headers: dict[str, str], body: bytes) -> None:
        with self.lock:
            self.requests.append(
                {"method": method, "path": path, "headers": headers, "body": body}
            )

    def snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.requests)


class _StubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: Any) -> None:
        pass

    @property
    def recorder(self) -> _Recorder:
        return self.server.recorder  # type: ignore[attr-defined]

    def _body(self) -> bytes:
        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            length = 0
        return self.rfile.read(length) if length > 0 else b""

    def _recorded(self, body: bytes) -> None:
        self.close_connection = True
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.recorder.record(self.command, self.path, headers, body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        content_type: str = "application/json",
    ) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", "upstream_session=1; HttpOnly")
        self.send_header("Keep-Alive", "timeout=5")
        self.send_header("Connection", "close")
        self.send_header("X-Upstream", "ok")
        self.send_header("X-Received-Authorization", self.headers.get("Authorization", ""))
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()

    def _event_stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Set-Cookie", "stream_cookie=1")
        self.end_headers()
        self.wfile.write(b"data: first\n\n")
        self.wfile.flush()
        self.recorder.first_sent.set()
        self.recorder.second_gate.wait(timeout=5)
        self.wfile.write(b"data: second\n\n")
        self.wfile.flush()
        self.recorder.second_sent.set()
        while not self.recorder.stop_events.is_set():
            readable, _, _ = select.select([self.connection], [], [], 0.02)
            if not readable:
                continue
            try:
                peek = self.connection.recv(1, socket.MSG_PEEK)
            except OSError:
                peek = b""
            if not peek:
                self.recorder.upstream_closed.set()
                return

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._recorded(b"")
        if self.headers.get("Authorization") != self.server.auth_header:  # type: ignore[attr-defined]
            self._send_json(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0]
        if path == "/api/info":
            delay = getattr(self.server, "info_delay", 0.0)
            if delay:
                time.sleep(delay)
            self._send_json(200, {"version": "2.6.4"})
        elif path == "/api/event":
            self._event_stream()
        elif path == "/api/session":
            self._send_json(200, {"sessions": []})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = self._body()
        self._recorded(body)
        if self.headers.get("Authorization") != self.server.auth_header:  # type: ignore[attr-defined]
            self._send_json(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0]
        if path == "/api/session":
            try:
                payload = json.loads(body)
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json(400, {"error": "invalid json"})
                return
            self._send_json(
                201,
                {"id": "ses_1", "location": payload.get("location")},
                content_type="application/json; charset=utf-8",
            )
        elif path.endswith("/prompt") or path.endswith("/interrupt"):
            self._send_json(200, {"ok": True})
        else:
            self._send_json(404, {"error": "not found"})

    def do_PATCH(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = self._body()
        self._recorded(body)
        if self.headers.get("Authorization") != self.server.auth_header:  # type: ignore[attr-defined]
            self._send_json(401, {"error": "unauthorized"})
            return
        self._send_json(200, {"updated": True})


class _StubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, project_root: str, auth_header: str) -> None:
        self.recorder = _Recorder()
        self.project_root = project_root
        self.auth_header = auth_header
        self.info_delay = 0.0
        super().__init__(("127.0.0.1", 0), _StubHandler)


@dataclass(frozen=True)
class _Stub:
    server: _StubServer
    recorder: _Recorder
    base_url: str
    password: str
    auth_header: str
    project_root: str


@pytest.fixture
def stub(tmp_path):
    project_root = tmp_path / "project"
    project_root.mkdir()
    password = "pw-chat-proxy-s3cret-9f2a"
    token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
    auth_header = f"Basic {token}"
    server = _StubServer(str(project_root), auth_header)
    thread = threading.Thread(
        target=lambda: server.serve_forever(poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    value = _Stub(
        server=server,
        recorder=server.recorder,
        base_url=f"http://127.0.0.1:{server.server_port}",
        password=password,
        auth_header=auth_header,
        project_root=str(project_root),
    )
    try:
        yield value
    finally:
        server.recorder.second_gate.set()
        server.recorder.stop_events.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@dataclass(frozen=True)
class _Upstream:
    base_url: str
    auth_header: str
    project_root: str


class _Manager:
    """Minimal stand-in for ChatProcessManager's proxy-only hand-over."""

    def __init__(self, upstream: _Upstream | None) -> None:
        self.upstream = upstream
        self.handover_calls = 0

    def _upstream(self) -> _Upstream | None:
        self.handover_calls += 1
        return self.upstream


def _manager_for(stub: _Stub) -> _Manager:
    return _Manager(
        _Upstream(
            base_url=stub.base_url,
            auth_header=stub.auth_header,
            project_root=stub.project_root,
        )
    )


def _make_request(
    method: str,
    path: str,
    *,
    body: bytes = b"",
    query: str = "",
    headers: dict[str, str] | None = None,
    include_length: bool = True,
) -> Request:
    sent_headers: dict[str, str] = {"host": "127.0.0.1:44331"}
    if include_length and body:
        sent_headers["content-length"] = str(len(body))
    if headers:
        sent_headers.update(headers)
    raw_headers = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in sent_headers.items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "headers": raw_headers,
        "server": ("127.0.0.1", 44331),
        "client": ("127.0.0.1", 50000),
        "root_path": "",
    }
    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return Request(scope, receive)


async def _read_response(response: Any) -> bytes:
    if hasattr(response, "body_iterator"):
        chunks = [chunk async for chunk in response.body_iterator]
        return b"".join(chunks)
    return bytes(response.body)


def _assert_no_secret(response: Any, body: bytes, *secrets: str) -> None:
    surface = body.decode("utf-8", errors="replace")
    for name, value in response.headers.items():
        surface += f"\n{name}: {value}"
    for secret in secrets:
        assert secret not in surface


def test_allowed_json_round_trip_adds_credential_and_filters_headers(stub) -> None:
    async def run() -> None:
        request = _make_request(
            "GET",
            "/api/info",
            headers={
                "authorization": "Bearer browser-token",
                "cookie": "browser_session=1",
                "host": "evil.example",
                "x-custom": "kept",
            },
        )
        response = await chat_proxy.forward_request(request, "/api/info", _manager_for(stub))
        body = await _read_response(response)

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/json"
        assert json.loads(body) == {"version": "2.6.4"}
        assert "set-cookie" not in response.headers
        assert "keep-alive" not in response.headers
        assert "server" not in response.headers
        assert "x-received-authorization" not in response.headers
        assert response.headers.get("x-upstream") == "ok"
        _assert_no_secret(
            response,
            body,
            stub.password,
            stub.auth_header,
            stub.base_url,
            stub.auth_header.split(" ", 1)[1],
        )

        recorded = stub.recorder.snapshot()
        assert len(recorded) == 1
        upstream_headers = recorded[0]["headers"]
        assert recorded[0]["method"] == "GET"
        assert recorded[0]["path"] == "/api/info"
        assert upstream_headers["authorization"] == stub.auth_header
        assert "cookie" not in upstream_headers
        assert upstream_headers["host"] == stub.base_url.removeprefix("http://")
        assert upstream_headers["x-custom"] == "kept"

    asyncio.run(run())


def test_allowed_query_and_status_pass_through(stub) -> None:
    async def run() -> None:
        request = _make_request("GET", "/api/session", query="project=p&limit=10")
        response = await chat_proxy.forward_request(request, "/api/session", _manager_for(stub))
        body = await _read_response(response)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/json"
        assert json.loads(body) == {"sessions": []}
        assert stub.recorder.snapshot()[0]["path"] == "/api/session?project=p&limit=10"
        _assert_no_secret(response, body, stub.password, stub.auth_header, stub.base_url)

    asyncio.run(run())


def test_refused_route_gets_generic_404_before_manager_or_upstream(stub) -> None:
    async def run() -> None:
        for method, path, query in (
            ("POST", "/api/shell", ""),
            ("GET", "/api/event", "extra=1"),
            ("DELETE", "/api/session/ses_1", ""),
        ):
            manager = _manager_for(stub)
            request = _make_request(method, path, query=query, body=b"{}")
            response = await chat_proxy.forward_request(request, path, manager)
            body = await _read_response(response)
            assert response.status_code == 404
            assert json.loads(body) == chat_proxy.ERROR_BODY
            assert manager.handover_calls == 0
            _assert_no_secret(response, body, stub.password, stub.auth_header, stub.base_url)
        assert stub.recorder.snapshot() == []

    asyncio.run(run())


def test_session_directory_is_limited_to_project_root(stub) -> None:
    async def run() -> None:
        manager = _manager_for(stub)

        omitted = _make_request(
            "POST",
            "/api/session",
            body=json.dumps({"title": "chat"}).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        response = await chat_proxy.forward_request(omitted, "/api/session", manager)
        body = await _read_response(response)
        assert response.status_code == 201
        assert response.headers["content-type"] == "application/json; charset=utf-8"
        sent = json.loads(stub.recorder.snapshot()[0]["body"])
        assert sent["title"] == "chat"
        assert sent["location"] == {"directory": stub.project_root}
        assert json.loads(body)["location"] == {"directory": stub.project_root}

        matching = _make_request(
            "POST",
            "/api/session",
            body=json.dumps({"location": {"directory": stub.project_root}}).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        response = await chat_proxy.forward_request(matching, "/api/session", manager)
        body = await _read_response(response)
        assert response.status_code == 201
        assert response.headers["content-type"] == "application/json; charset=utf-8"

        for payload in (
            {"location": {"directory": "/tmp/elsewhere"}},
            {"location": {"path": stub.project_root, "directory": "/tmp/elsewhere"}},
            {"location": {"directory": "../outside"}},
            {"location": "not-an-object"},
        ):
            before = len(stub.recorder.snapshot())
            request = _make_request(
                "POST",
                "/api/session",
                body=json.dumps(payload).encode("utf-8"),
                headers={"content-type": "application/json"},
            )
            response = await chat_proxy.forward_request(request, "/api/session", manager)
            body = await _read_response(response)
            assert response.status_code == 400
            assert json.loads(body) == chat_proxy.ERROR_BODY
            assert len(stub.recorder.snapshot()) == before
            _assert_no_secret(response, body, stub.password, stub.auth_header, stub.base_url)

        before = len(stub.recorder.snapshot())
        malformed = _make_request(
            "POST",
            "/api/session",
            body=b"{not-json",
            headers={"content-type": "application/json"},
        )
        response = await chat_proxy.forward_request(malformed, "/api/session", manager)
        body = await _read_response(response)
        assert response.status_code == 400
        assert json.loads(body) == chat_proxy.ERROR_BODY
        assert len(stub.recorder.snapshot()) == before

        # A null location is an omitted directory: the proxy fills in the root.
        null_location = _make_request(
            "POST",
            "/api/session",
            body=json.dumps({"location": None, "title": "t"}).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        response = await chat_proxy.forward_request(null_location, "/api/session", manager)
        assert response.status_code == 201
        sent = json.loads(stub.recorder.snapshot()[-1]["body"])
        assert sent["location"] == {"directory": stub.project_root}
        _assert_no_secret(response, await _read_response(response), stub.password, stub.auth_header)

    asyncio.run(run())


def test_request_body_over_one_mebibyte_gets_413(stub) -> None:
    async def run() -> None:
        manager = _manager_for(stub)
        oversized = b"{" + b" " * chat_proxy.MAX_BODY_BYTES + b"}"
        assert len(oversized) > chat_proxy.MAX_BODY_BYTES
        for include_length in (True, False):
            request = _make_request(
                "POST",
                "/api/session",
                body=oversized,
                headers={"content-type": "application/json"},
                include_length=include_length,
            )
            response = await chat_proxy.forward_request(request, "/api/session", manager)
            body = await _read_response(response)
            assert response.status_code == 413
            assert json.loads(body) == chat_proxy.ERROR_BODY
            _assert_no_secret(response, body, stub.password, stub.auth_header, stub.base_url)
        assert stub.recorder.snapshot() == []

    asyncio.run(run())


def test_event_stream_arrives_chunk_by_chunk_and_closes_upstream(stub) -> None:
    async def run() -> None:
        request = _make_request("GET", "/api/event")
        response = await chat_proxy.forward_request(request, "/api/event", _manager_for(stub))
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
        assert "set-cookie" not in response.headers
        iterator = response.body_iterator

        async def read_until(marker: bytes) -> bytes:
            data = b""
            while marker not in data:
                chunk = await asyncio.wait_for(anext(iterator), timeout=2.0)
                data += chunk
            return data

        # The stub withholds the second event until the test releases its gate,
        # so seeing the first one proves the proxy did not buffer the stream.
        first = await read_until(b"data: first")
        assert b"data: first" in first
        assert stub.recorder.first_sent.wait(timeout=2.0)
        assert not stub.recorder.second_sent.is_set()

        stub.recorder.second_gate.set()
        second = await read_until(b"data: second")
        assert b"data: second" in second
        assert not stub.recorder.upstream_closed.is_set()

        await iterator.aclose()
        assert stub.recorder.upstream_closed.wait(timeout=3.0)

    asyncio.run(run())


def test_upstream_down_gets_generic_502(stub) -> None:
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", 0))
    port = holder.getsockname()[1]
    holder.close()
    manager = _Manager(
        _Upstream(
            base_url=f"http://127.0.0.1:{port}",
            auth_header=stub.auth_header,
            project_root=stub.project_root,
        )
    )

    async def run() -> None:
        request = _make_request("GET", "/api/info")
        response = await chat_proxy.forward_request(request, "/api/info", manager)
        body = await _read_response(response)
        assert response.status_code == 502
        assert json.loads(body) == chat_proxy.ERROR_BODY
        _assert_no_secret(
            response,
            body,
            stub.password,
            stub.auth_header,
            f"127.0.0.1:{port}",
            "Connect",
            "Connection",
            "refused",
        )

    asyncio.run(run())


def test_upstream_timeout_gets_generic_502(stub, monkeypatch) -> None:
    monkeypatch.setattr(chat_proxy, "_READ_TIMEOUT_SECONDS", 0.05)
    stub.server.info_delay = 0.3
    manager = _manager_for(stub)

    async def run() -> None:
        request = _make_request("GET", "/api/info")
        response = await chat_proxy.forward_request(request, "/api/info", manager)
        body = await _read_response(response)
        assert response.status_code == 502
        assert json.loads(body) == chat_proxy.ERROR_BODY
        _assert_no_secret(
            response,
            body,
            stub.password,
            stub.auth_header,
            stub.base_url,
            "timed out",
            "Timeout",
        )

    asyncio.run(run())


def test_no_running_server_gets_generic_409(stub) -> None:
    manager = _Manager(None)

    async def run() -> None:
        request = _make_request("GET", "/api/info")
        response = await chat_proxy.forward_request(request, "/api/info", manager)
        body = await _read_response(response)
        assert response.status_code == 409
        assert json.loads(body) == chat_proxy.ERROR_BODY
        assert manager.handover_calls == 1
        _assert_no_secret(response, body, stub.password, stub.auth_header, stub.base_url)

    asyncio.run(run())
    assert stub.recorder.snapshot() == []
