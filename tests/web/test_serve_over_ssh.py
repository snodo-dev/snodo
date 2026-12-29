"""Behavior tests for showing the dashboard address to someone over ssh."""

from __future__ import annotations

import io
import socket
import threading
from unittest.mock import Mock

import pytest

from snodo.web import app


class Stream(io.StringIO):
    def __init__(self, value="", *, terminal=True):
        super().__init__(value)
        self.terminal = terminal

    def isatty(self):
        return self.terminal


def _bound_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(socket.SOMAXCONN)
    return sock


@pytest.fixture
def bound(monkeypatch):
    sock = _bound_socket()
    monkeypatch.setattr(app, "_bind_socket", lambda _port=None: sock)
    yield sock
    sock.close()


@pytest.fixture
def server(monkeypatch):
    instances = []

    class StandInServer:
        def __init__(self, config):
            self.config = config
            self.sockets = []
            instances.append(self)

        def run(self, sockets):
            self.sockets = list(sockets)

    monkeypatch.setattr(app.uvicorn, "Server", StandInServer)
    return instances


@pytest.fixture
def no_threads(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a browser thread must not start over ssh")

    monkeypatch.setattr(app.threading, "Thread", refuse)


def test_serve_over_ssh_names_port_user_and_server(
    bound, server, no_threads, monkeypatch, capsys
):
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    monkeypatch.setattr(app.getpass, "getuser", lambda: "alice")

    app.serve([])

    port = bound.getsockname()[1]
    out = capsys.readouterr().out
    assert app.SSH_NOTICE in out
    assert f"ssh -N -L {port}:127.0.0.1:{port} alice@203.0.113.1" in out
    assert "Press Enter" not in out
    assert server[0].config.port == port


def test_serve_with_callback_also_shows_tunnel(
    bound, server, no_threads, monkeypatch, capsys
):
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    monkeypatch.setattr(app.getpass, "getuser", lambda: "alice")
    seen = []

    app.serve([], on_ready=seen.append)

    port = bound.getsockname()[1]
    out = capsys.readouterr().out
    assert seen == [f"http://127.0.0.1:{port}"]
    assert app.SSH_NOTICE in out
    assert f"ssh -N -L {port}:127.0.0.1:{port} alice@203.0.113.1" in out


def test_serve_with_only_ssh_tty_uses_the_computer_name(
    bound, server, no_threads, monkeypatch, capsys
):
    monkeypatch.setenv("SSH_TTY", "/dev/pts/1")
    monkeypatch.setattr(app.getpass, "getuser", lambda: "alice")
    monkeypatch.setattr(app.socket, "gethostname", lambda: "gpu-box")

    app.serve([])

    port = bound.getsockname()[1]
    out = capsys.readouterr().out
    assert app.SSH_NOTICE in out
    assert f"ssh -N -L {port}:127.0.0.1:{port} alice@gpu-box" in out


def test_serve_prints_an_ipv6_address_the_way_ssh_accepts_it(
    bound, server, no_threads, monkeypatch, capsys
):
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 2001:db8::1 22")
    monkeypatch.setattr(app.getpass, "getuser", lambda: "alice")

    app.serve([])

    port = bound.getsockname()[1]
    out = capsys.readouterr().out
    command = f"ssh -N -L {port}:127.0.0.1:{port} alice@2001:db8::1"
    assert command in out
    assert "alice@[2001:db8::1]" not in out


def test_without_ssh_the_dashboard_is_unchanged(bound, server, monkeypatch, capsys):
    monkeypatch.setattr(app, "_offer_browser", lambda *_args: None)

    app.serve([])

    port = bound.getsockname()[1]
    out = capsys.readouterr().out
    assert out == f"Serving Snodo dashboard at http://127.0.0.1:{port}\n"
    assert app.SSH_NOTICE not in out


def test_enter_and_typing_open_no_browser_over_ssh(no_threads, monkeypatch):
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    monkeypatch.setattr(app.getpass, "getuser", lambda: "alice")
    output = Stream()
    opener = Mock(return_value=True)

    app._offer_browser(
        "http://127.0.0.1:44331#/now",
        Stream("\n"),
        output,
        opener,
    )

    text = output.getvalue()
    assert app.SSH_NOTICE in text
    assert "ssh -N -L 44331:127.0.0.1:44331 alice@203.0.113.1" in text
    assert "Press Enter" not in text
    opener.assert_not_called()


def test_without_ssh_enter_still_opens_the_browser(monkeypatch):
    created = []
    real_thread = threading.Thread

    def make_thread(*args, **kwargs):
        thread = real_thread(*args, **kwargs)
        created.append(thread)
        return thread

    monkeypatch.setattr(app.threading, "Thread", make_thread)
    output = Stream()
    opener = Mock(return_value=True)

    app._offer_browser("http://127.0.0.1:44331", Stream("\n"), output, opener)

    assert len(created) == 1
    created[0].join(timeout=2)
    assert not created[0].is_alive()
    assert output.getvalue() == (
        "Press Enter to open it in your browser (Ctrl+C stops the server).\n"
    )
    opener.assert_called_once_with("http://127.0.0.1:44331")
