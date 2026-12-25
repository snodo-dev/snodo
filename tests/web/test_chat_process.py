"""Tests for the private opencode process manager behind the dashboard chat."""

from __future__ import annotations

import base64
from dataclasses import FrozenInstanceError
import json
import os
from pathlib import Path
import sys
import time

import pytest

from snodo.web.chat_config import build_chat_config
from snodo.web.chat_process import ChatProcessManager, ChatUpstream

_STATUS_KEYS = {"running", "project", "version"}

_FAKE_SCRIPT = """#!{python}
import base64
import json
import os
import signal
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def dump(env_name, value):
    path = os.environ.get(env_name)
    if path:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(value)


if "--version" in sys.argv:
    print(os.environ.get("FAKE_OPENCODE_VERSION", "opencode v2.6.4"))
    sys.exit(0)

dump("FAKE_OPENCODE_ARGV_FILE", json.dumps(sys.argv))
dump("FAKE_OPENCODE_PID_FILE", str(os.getpid()))
dump("FAKE_OPENCODE_CWD_FILE", os.getcwd())
dump("FAKE_OPENCODE_ENV_FILE", json.dumps({{
    "OPENCODE_SERVER_PASSWORD": os.environ.get("OPENCODE_SERVER_PASSWORD"),
    "OPENCODE_SERVER_USERNAME": os.environ.get("OPENCODE_SERVER_USERNAME"),
    "OPENCODE_SERVER_USERNAME_PRESENT": "OPENCODE_SERVER_USERNAME" in os.environ,
    "OPENCODE_CONFIG_CONTENT": os.environ.get("OPENCODE_CONFIG_CONTENT"),
}}))

password = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
expected = "Basic " + base64.b64encode(
    ("opencode:" + password).encode("utf-8")
).decode("ascii")
print("fake starting password=" + password + " auth=" + expected, flush=True)

mode = os.environ.get("FAKE_OPENCODE_MODE", "serve")
if mode == "silent":
    while True:
        time.sleep(0.2)
if mode == "exit-early":
    sys.exit(1)
if mode == "ignore-term":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

host = "127.0.0.1"
port = 0
args = sys.argv[1:]
if "--hostname" in args:
    host = args[args.index("--hostname") + 1]
if "--port" in args:
    port = int(args[args.index("--port") + 1])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path != "/api/info":
            self.send_response(404)
            self.end_headers()
            return
        if self.headers.get("Authorization") != expected:
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({{"version": "2.6.4"}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer((host, port), Handler)
server.serve_forever()
"""


def _fake_opencode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mode: str = "serve",
    version: str = "opencode v2.6.4",
) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    executable = bin_dir / "opencode"
    executable.write_text(_FAKE_SCRIPT.format(python=sys.executable), encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("FAKE_OPENCODE_MODE", mode)
    monkeypatch.setenv("FAKE_OPENCODE_VERSION", version)
    return executable


def _project(tmp_path: Path, name: str = "project") -> Path:
    root = tmp_path / name
    root.mkdir()
    return root


def _password_from(value: ChatUpstream) -> tuple[str, str]:
    assert value.auth_header.startswith("Basic ")
    encoded = value.auth_header.removeprefix("Basic ")
    user, _, password = base64.b64decode(encoded).decode("utf-8").partition(":")
    return user, password


def _wait_for_buffer(manager: ChatProcessManager) -> str:
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        output = manager._diagnostic_output()
        if "[redacted]" in output:
            return output
        time.sleep(0.02)
    return manager._diagnostic_output()


@pytest.fixture
def make_manager():
    managers: list[ChatProcessManager] = []

    def factory(**kwargs) -> ChatProcessManager:
        manager = ChatProcessManager(**kwargs)
        managers.append(manager)
        return manager

    yield factory
    for manager in managers:
        manager.stop()


def test_start_reports_running_status_and_proxy_handover(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    fake = _fake_opencode(tmp_path, monkeypatch)
    argv_file = tmp_path / "argv.json"
    cwd_file = tmp_path / "cwd.txt"
    env_file = tmp_path / "env.json"
    pid_file = tmp_path / "pid.txt"
    monkeypatch.setenv("FAKE_OPENCODE_ARGV_FILE", str(argv_file))
    monkeypatch.setenv("FAKE_OPENCODE_CWD_FILE", str(cwd_file))
    monkeypatch.setenv("FAKE_OPENCODE_ENV_FILE", str(env_file))
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()

    assert manager.status() == {"running": False, "project": None, "version": None}
    assert manager._upstream() is None

    result = manager.start("demo", project, "provider/model-1.2:x_y")

    assert set(result) == _STATUS_KEYS
    assert result == {
        "running": True,
        "project": "demo",
        "version": "2.6.4",
    }
    assert manager.status() == result
    assert set(manager.status()) == _STATUS_KEYS

    upstream = manager._upstream()
    assert isinstance(upstream, ChatUpstream)
    assert upstream.project_root == str(project.resolve())
    assert upstream.base_url.startswith("http://127.0.0.1:")
    user, password = _password_from(upstream)
    assert user == "opencode"
    assert password
    assert password not in {"", "opencode"}

    argv = json.loads(argv_file.read_text(encoding="utf-8"))
    assert argv[0] == str(fake)
    assert argv[1:3] == ["serve", "--hostname"]
    assert argv[3] == "127.0.0.1"
    assert argv[4] == "--port"
    port = int(argv[5])
    assert len(argv) == 6
    assert upstream.base_url == f"http://127.0.0.1:{port}"
    assert password not in " ".join(argv)
    assert "Basic" not in " ".join(argv)
    assert not any(part.lower().startswith("--cors") for part in argv)
    assert cwd_file.read_text(encoding="utf-8") == str(project.resolve())

    env = json.loads(env_file.read_text(encoding="utf-8"))
    assert env["OPENCODE_SERVER_PASSWORD"] == password
    assert env["OPENCODE_SERVER_USERNAME_PRESENT"] is False
    assert env["OPENCODE_SERVER_USERNAME"] is None
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"]) == build_chat_config(
        project.resolve(), "provider/model-1.2:x_y"
    )

    with pytest.raises(FrozenInstanceError):
        upstream.base_url = "http://example.invalid"  # type: ignore[misc]


def test_status_errors_strings_and_handover_never_expose_secrets(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    other = _project(tmp_path, "other")
    _fake_opencode(tmp_path, monkeypatch)
    manager = make_manager()
    assert "error" not in manager.start("demo", project)

    upstream = manager._upstream()
    assert upstream is not None
    _, password = _password_from(upstream)
    encoded = upstream.auth_header.removeprefix("Basic ")
    status = manager.status()
    other_error = manager.start("other", other)
    assert "error" in other_error
    diagnostics = manager._diagnostic_output()
    text_forms = [
        json.dumps(status),
        json.dumps(other_error),
        str(manager),
        repr(manager),
        str(upstream),
        repr(upstream),
        diagnostics,
    ]
    for text in text_forms:
        assert password not in text
        assert encoded not in text
        assert upstream.auth_header not in text
    for text in text_forms[:6]:
        assert upstream.base_url not in text
        assert "127.0.0.1" not in text
        assert str(project) not in text
        assert str(other) not in text
        assert "Basic" not in text
    assert password not in repr(manager._running)
    assert str(manager._running) == "<_RunningServer redacted>"
    assert str(upstream) == "<ChatUpstream redacted>"
    assert repr(upstream) == "ChatUpstream(<redacted>)"


def test_wrong_project_is_refused_and_same_project_start_is_a_no_op(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    other = _project(tmp_path, "other")
    pid_file = tmp_path / "pid.txt"
    _fake_opencode(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()

    assert manager.start("demo", project)["running"] is True
    first_pid = pid_file.read_text(encoding="utf-8")
    first_upstream = manager._upstream()
    assert first_upstream is not None

    refused = manager.start("other", other)
    assert "error" in refused
    assert "another project" in refused["error"]
    assert manager.status()["project"] == "demo"
    assert manager._upstream() == first_upstream

    again = manager.start("demo", project, "another/model")
    assert again == manager.status()
    assert again["running"] is True
    assert pid_file.read_text(encoding="utf-8") == first_pid
    assert manager._upstream() == first_upstream


def test_stop_ends_the_process_group_and_clears_state(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    pid_file = tmp_path / "pid.txt"
    _fake_opencode(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()
    assert manager.start("demo", project)["running"] is True
    pid = int(pid_file.read_text(encoding="utf-8"))
    os.kill(pid, 0)

    manager.stop()

    assert manager.status() == {"running": False, "project": None, "version": None}
    assert manager._upstream() is None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    manager.stop()


def test_stop_forcefully_ends_a_process_that_ignores_term(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    pid_file = tmp_path / "pid.txt"
    _fake_opencode(tmp_path, monkeypatch, mode="ignore-term")
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()
    manager._stop_grace = 0.15
    assert manager.start("demo", project)["running"] is True
    pid = int(pid_file.read_text(encoding="utf-8"))

    manager.stop()

    assert manager.status()["running"] is False
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_start_failure_when_fake_never_answers_is_bounded_and_clean(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    fake = _fake_opencode(tmp_path, monkeypatch, mode="silent")
    pid_file = tmp_path / "pid.txt"
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager(ready_timeout=0.35)

    started = time.monotonic()
    result = manager.start("demo", project)
    elapsed = time.monotonic() - started

    assert "error" in result
    assert "not become ready" in result["error"]
    assert elapsed < 3.0
    assert manager.status() == {"running": False, "project": None, "version": None}
    assert manager._upstream() is None
    assert str(fake) not in result["error"]
    assert str(project) not in result["error"]
    assert str(tmp_path) not in result["error"]
    assert "Basic" not in result["error"]
    assert "password" not in result["error"].lower()
    pid_text = pid_file.read_text(encoding="utf-8").strip() if pid_file.exists() else ""
    if pid_text:
        pid = int(pid_text)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_child_exiting_early_returns_plain_error(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    fake = _fake_opencode(tmp_path, monkeypatch, mode="exit-early")
    manager = make_manager(ready_timeout=0.5)

    result = manager.start("demo", project)

    assert "error" in result
    assert "stopped before it became ready" in result["error"]
    assert str(fake) not in result["error"]
    assert str(project) not in result["error"]
    assert "Basic" not in result["error"]
    assert manager.status()["running"] is False


@pytest.mark.parametrize("model", ["bad model", "bad;model", "bad\nmodel", "bad\\model", "ü/model"])
def test_invalid_model_name_is_refused_before_launch(
    tmp_path, monkeypatch, make_manager, model
) -> None:
    project = _project(tmp_path)
    pid_file = tmp_path / "pid.txt"
    _fake_opencode(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()

    result = manager.start("demo", project, model)

    assert "error" in result
    assert "model name" in result["error"]
    assert manager.status()["running"] is False
    assert not pid_file.exists()


@pytest.mark.parametrize("root", ["missing", "file"])
def test_invalid_project_root_is_refused_before_launch(
    tmp_path, monkeypatch, make_manager, root
) -> None:
    _project(tmp_path)
    if root == "missing":
        invalid = tmp_path / "does-not-exist"
    else:
        invalid = tmp_path / "plain-file"
        invalid.write_text("not a directory", encoding="utf-8")
    pid_file = tmp_path / "pid.txt"
    _fake_opencode(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()

    result = manager.start("demo", invalid)

    assert "error" in result
    assert "existing directory" in result["error"]
    assert manager.status()["running"] is False
    assert not pid_file.exists()


@pytest.mark.parametrize("name", ["bad\nname", "bad\x00name", "bad\x1fname", ""])
def test_invalid_project_name_is_refused_before_launch(
    tmp_path, monkeypatch, make_manager, name
) -> None:
    project = _project(tmp_path)
    pid_file = tmp_path / "pid.txt"
    _fake_opencode(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_OPENCODE_PID_FILE", str(pid_file))
    manager = make_manager()

    result = manager.start(name, project)

    assert "error" in result
    assert "project name" in result["error"]
    assert manager.status()["running"] is False
    assert not pid_file.exists()


def test_parent_password_and_username_do_not_reach_the_child(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    env_file = tmp_path / "env.json"
    _fake_opencode(tmp_path, monkeypatch)
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", "parent-stale-password")
    monkeypatch.setenv("OPENCODE_SERVER_USERNAME", "parent-stale-user")
    monkeypatch.setenv("FAKE_OPENCODE_ENV_FILE", str(env_file))
    manager = make_manager()

    result = manager.start("demo", project)

    assert result["running"] is True
    upstream = manager._upstream()
    assert upstream is not None
    _, password = _password_from(upstream)
    env = json.loads(env_file.read_text(encoding="utf-8"))
    assert env["OPENCODE_SERVER_PASSWORD"] != "parent-stale-password"
    assert env["OPENCODE_SERVER_PASSWORD"] == password
    assert env["OPENCODE_SERVER_USERNAME_PRESENT"] is False
    assert env["OPENCODE_SERVER_USERNAME"] is None


def test_child_output_keeps_password_out_of_the_buffer(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    _fake_opencode(tmp_path, monkeypatch)
    manager = make_manager()
    assert manager.start("demo", project)["running"] is True
    upstream = manager._upstream()
    assert upstream is not None
    _, password = _password_from(upstream)
    encoded = upstream.auth_header.removeprefix("Basic ")

    output = _wait_for_buffer(manager)

    assert "[redacted]" in output
    assert "fake starting" in output
    assert password not in output
    assert encoded not in output
    assert upstream.auth_header not in output


def test_missing_and_unsupported_opencode_are_refused(
    tmp_path, monkeypatch, make_manager
) -> None:
    project = _project(tmp_path)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    manager = make_manager()
    missing = manager.start("demo", project)
    assert "error" in missing
    assert "opencode" in missing["error"].lower()
    assert manager.status()["running"] is False

    _fake_opencode(tmp_path, monkeypatch, version="opencode v1.2.3")
    unsupported = manager.start("demo", project)
    assert "error" in unsupported
    assert "version 2" in unsupported["error"]
    assert manager.status()["running"] is False
