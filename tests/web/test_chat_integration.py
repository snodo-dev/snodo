"""End-to-end test of the dashboard chat server against a fake opencode binary."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import signal
import sys
import time
from typing import Any

import pytest
from starlette.testclient import TestClient

from snodo.web import app as dashboard_app
from snodo.web.projects import Project

_GENERIC_PROXY_ERROR = {"error": "Chat request failed."}
_TOKEN_ERROR = {"error": "Invalid page token."}

_FAKE_SCRIPT = r'''#!__PYTHON__
import base64
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def append_line(env_name, value):
    path = os.environ.get(env_name)
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(value + "\n")


if "--version" in sys.argv:
    print("opencode v2.6.4")
    sys.exit(0)

password = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
expected = "Basic " + base64.b64encode(
    ("opencode:" + password).encode("utf-8")
).decode("ascii")
append_line("FAKE_OPENCODE_PASSWORDS_FILE", password)
append_line("FAKE_OPENCODE_PIDS_FILE", str(os.getpid()))

args = sys.argv[1:]
host = "127.0.0.1"
port = 0
if "--hostname" in args:
    host = args[args.index("--hostname") + 1]
if "--port" in args:
    port = int(args[args.index("--port") + 1])

requests_path = os.environ.get("FAKE_OPENCODE_REQUESTS_FILE")
requests_lock = threading.Lock()


def record(method, path, body, authorized):
    if not requests_path:
        return
    entry = {
        "method": method,
        "path": path,
        "body": body.decode("utf-8", errors="replace"),
        "authorized": authorized,
    }
    with requests_lock:
        with open(requests_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _read_body(self):
        raw = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw)
        except ValueError:
            length = 0
        return self.rfile.read(length) if length > 0 else b""

    def _authorized(self):
        return self.headers.get("Authorization") == expected

    def _send_json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header(
            "X-Received-Authorization", self.headers.get("Authorization", "")
        )
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()

    def _send_event_stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for event in (
            {"type": "server.connected", "properties": {}},
            {"type": "session.updated", "properties": {"id": "ses_1"}},
        ):
            line = "data: " + json.dumps(event) + "\n\n"
            self.wfile.write(line.encode("utf-8"))
            self.wfile.flush()
        self.close_connection = True

    def _handle(self, method):
        body = self._read_body() if method in {"POST", "PATCH"} else b""
        authorized = self._authorized()
        record(method, self.path, body, authorized)
        if not authorized:
            self._send_json(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0]
        segments = [part for part in path.split("/") if part]
        if method == "GET" and path == "/api/info":
            self._send_json(200, {"version": "2.6.4"})
        elif method == "GET" and path == "/api/project":
            self._send_json(
                200,
                {"projects": [{"id": "proj_1", "directory": os.getcwd()}]},
            )
        elif method == "GET" and path == "/api/session":
            self._send_json(200, {"sessions": [{"id": "ses_1"}]})
        elif method == "POST" and path == "/api/session":
            try:
                payload = json.loads(body) if body else {}
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json(400, {"error": "invalid json"})
                return
            self._send_json(
                201, {"id": "ses_1", "location": payload.get("location")}
            )
        elif method == "POST" and path.endswith("/prompt") and len(segments) == 4:
            self._send_json(200, {"id": "msg_1", "ok": True})
        elif method == "GET" and path == "/api/event":
            self._send_event_stream()
        elif (
            method == "GET"
            and len(segments) == 3
            and segments[:2] == ["api", "session"]
        ):
            self._send_json(200, {"id": segments[2]})
        elif (
            method == "PATCH"
            and len(segments) == 3
            and segments[:2] == ["api", "session"]
        ):
            self._send_json(200, {"id": segments[2], "updated": True})
        else:
            # Anything the allow-list should refuse answers with a
            # distinguishable success so a leaked request fails visibly.
            self._send_json(200, {"reached": path})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PATCH(self):
        self._handle("PATCH")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


Server((host, port), Handler).serve_forever(poll_interval=0.05)
'''


def _install_fake_opencode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "opencode"
    executable.write_text(
        _FAKE_SCRIPT.replace("__PYTHON__", sys.executable), encoding="utf-8"
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    requests_file = tmp_path / "requests.jsonl"
    pids_file = tmp_path / "pids.txt"
    passwords_file = tmp_path / "passwords.txt"
    monkeypatch.setenv("FAKE_OPENCODE_REQUESTS_FILE", str(requests_file))
    monkeypatch.setenv("FAKE_OPENCODE_PIDS_FILE", str(pids_file))
    monkeypatch.setenv("FAKE_OPENCODE_PASSWORDS_FILE", str(passwords_file))
    return requests_file, pids_file, passwords_file


def _read_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _read_pids(path: Path) -> list[int]:
    return [int(line) for line in _read_lines(path)]


def _read_requests(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in _read_lines(path)]


def _wait_until_gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(0.02)
    return False


def _stop_leftovers(manager: Any, pids_file: Path) -> None:
    try:
        manager.stop()
    finally:
        for pid in _read_pids(pids_file):
            try:
                os.kill(pid, 0)
            except OSError:
                continue
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            try:
                os.waitpid(pid, os.WNOHANG)
            except OSError:
                pass


def _assert_no_credentials(
    recorded: list[tuple[str, str, Any]], passwords_file: Path
) -> None:
    passwords = _read_lines(passwords_file)
    assert passwords
    assert all(passwords)
    forbidden = set(passwords)
    for password in passwords:
        encoded = base64.b64encode(
            ("opencode:" + password).encode("utf-8")
        ).decode("ascii")
        forbidden.add(encoded)
    for method, path, response in recorded:
        header_text = "\n".join(
            f"{name}: {value}"
            for name, value in response.headers.multi_items()
        )
        body_text = response.content.decode("utf-8", errors="replace")
        for secret in forbidden:
            assert secret not in header_text, (
                f"credential leaked in header of {method} {path}"
            )
            assert secret not in body_text, (
                f"credential leaked in body of {method} {path}"
            )


def test_dashboard_chat_end_to_end_against_fake_opencode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path / "demo"
    project_root.mkdir()
    other_root = tmp_path / "elsewhere"
    other_root.mkdir()
    requests_file, pids_file, passwords_file = _install_fake_opencode(
        tmp_path, monkeypatch
    )

    application = dashboard_app.create_app([Project("demo", project_root)])
    manager = application.state.chat_manager
    recorded: list[tuple[str, str, Any]] = []
    second_pid: int | None = None
    try:
        with TestClient(application, base_url="http://localhost") as client:

            def call(method: str, path: str, **kwargs: Any) -> Any:
                response = client.request(method, path, **kwargs)
                recorded.append((method, path, response))
                return response

            status = call("GET", "/api/chat/status")
            assert status.status_code == 200
            status_body = status.json()
            assert status_body["opencode"]["found"] is True
            assert status_body["opencode"]["supported"] is True
            assert status_body["opencode"]["major"] == 2
            assert "2.6.4" in status_body["opencode"]["version"]
            assert status_body["running"] is False
            assert status_body["project"] is None
            token = status_body["page_token"]
            assert isinstance(token, str) and token
            headers = {"X-Snodo-Page-Token": token}

            missing_token = call(
                "POST", "/api/chat/start", json={"project": "demo"}
            )
            assert missing_token.status_code == 403
            assert missing_token.json() == _TOKEN_ERROR
            wrong_token = call(
                "POST",
                "/api/chat/start",
                json={"project": "demo"},
                headers={"X-Snodo-Page-Token": "wrong-token"},
            )
            assert wrong_token.status_code == 403
            assert _read_pids(pids_file) == []

            bad_origin = call(
                "POST",
                "/api/chat/start",
                json={"project": "demo"},
                headers={**headers, "Origin": "http://evil.example"},
            )
            assert bad_origin.status_code == 403
            assert "Invalid Origin" in bad_origin.text
            assert _read_pids(pids_file) == []

            started = call(
                "POST",
                "/api/chat/start",
                json={"project": "demo"},
                headers=headers,
            )
            assert started.status_code == 200, started.text
            assert started.json() == {
                "running": True,
                "project": "demo",
                "version": "2.6.4",
            }
            pids = _read_pids(pids_file)
            assert len(pids) == 1
            first_pid = pids[0]
            os.kill(first_pid, 0)

            running = call("GET", "/api/chat/status")
            assert running.status_code == 200
            running_body = running.json()
            assert running_body["running"] is True
            assert running_body["project"] == "demo"
            assert running_body["page_token"] == token

            again = call(
                "POST",
                "/api/chat/start",
                json={"project": "demo"},
                headers=headers,
            )
            assert again.status_code == 200
            assert _read_pids(pids_file) == [first_pid]

            projects = call(
                "GET", "/api/chat/oc/api/project", headers=headers
            )
            assert projects.status_code == 200
            assert (
                projects.json()["projects"][0]["directory"]
                == str(project_root.resolve())
            )
            sessions = call(
                "GET", "/api/chat/oc/api/session", headers=headers
            )
            assert sessions.status_code == 200
            assert sessions.json()["sessions"][0]["id"] == "ses_1"

            before_refusals = _read_requests(requests_file)
            shell = call(
                "POST",
                "/api/chat/oc/api/shell",
                json={"command": "echo hi"},
                headers=headers,
            )
            assert shell.status_code == 404
            assert shell.json() == _GENERIC_PROXY_ERROR
            terminal = call(
                "GET", "/api/chat/oc/api/terminal", headers=headers
            )
            assert terminal.status_code == 404
            assert terminal.json() == _GENERIC_PROXY_ERROR
            assert _read_requests(requests_file) == before_refusals

            bad_forward_origin = call(
                "POST",
                "/api/chat/oc/api/session",
                json={},
                headers={**headers, "Origin": "http://evil.example"},
            )
            assert bad_forward_origin.status_code == 403
            assert "Invalid Origin" in bad_forward_origin.text
            assert _read_requests(requests_file) == before_refusals

            escaped = call(
                "POST",
                "/api/chat/oc/api/session",
                json={"location": {"directory": str(other_root)}},
                headers=headers,
            )
            assert escaped.status_code == 400
            assert escaped.json() == _GENERIC_PROXY_ERROR
            assert _read_requests(requests_file) == before_refusals

            created = call(
                "POST", "/api/chat/oc/api/session", json={}, headers=headers
            )
            assert created.status_code == 201
            created_body = created.json()
            assert created_body["id"] == "ses_1"
            assert (
                created_body["location"]["directory"]
                == str(project_root.resolve())
            )
            last_request = _read_requests(requests_file)[-1]
            assert last_request["method"] == "POST"
            assert last_request["path"] == "/api/session"
            assert last_request["authorized"] is True
            assert (
                json.loads(last_request["body"])["location"]["directory"]
                == str(project_root.resolve())
            )

            detail = call(
                "GET", "/api/chat/oc/api/session/ses_1", headers=headers
            )
            assert detail.status_code == 200
            assert detail.json() == {"id": "ses_1"}

            prompt_payload = {"parts": [{"type": "text", "text": "hello"}]}
            prompt = call(
                "POST",
                "/api/chat/oc/api/session/ses_1/prompt",
                json=prompt_payload,
                headers=headers,
            )
            assert prompt.status_code == 200
            assert prompt.json() == {"id": "msg_1", "ok": True}
            last_request = _read_requests(requests_file)[-1]
            assert last_request["method"] == "POST"
            assert last_request["path"] == "/api/session/ses_1/prompt"
            assert last_request["authorized"] is True
            assert json.loads(last_request["body"]) == prompt_payload

            events = call("GET", "/api/chat/oc/api/event", headers=headers)
            assert events.status_code == 200
            assert events.headers["content-type"].startswith("text/event-stream")
            assert "data: " in events.text
            assert "server.connected" in events.text
            assert "session.updated" in events.text
            last_request = _read_requests(requests_file)[-1]
            assert last_request["method"] == "GET"
            assert last_request["path"].startswith("/api/event")
            assert last_request["authorized"] is True

            stopped = call("POST", "/api/chat/stop", headers=headers)
            assert stopped.status_code == 200
            assert stopped.json() == {
                "running": False,
                "project": None,
                "version": None,
            }
            assert _wait_until_gone(first_pid), "stop left the fake process running"
            stopped_status = call("GET", "/api/chat/status")
            assert stopped_status.status_code == 200
            assert stopped_status.json()["running"] is False

            restarted = call(
                "POST",
                "/api/chat/start",
                json={"project": "demo"},
                headers=headers,
            )
            assert restarted.status_code == 200
            assert restarted.json()["running"] is True
            pids = _read_pids(pids_file)
            assert len(pids) == 2
            second_pid = pids[-1]
            assert second_pid != first_pid

        assert second_pid is not None
        assert _wait_until_gone(second_pid), (
            "application shutdown left the fake process running"
        )
        _assert_no_credentials(recorded, passwords_file)
    finally:
        _stop_leftovers(manager, pids_file)
