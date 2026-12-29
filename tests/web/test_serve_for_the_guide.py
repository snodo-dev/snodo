import socket

import pytest

from snodo.web import app


class StandInServer:
    instances = []

    def __init__(self, config):
        self.config = config
        self.events = []
        self.sockets = []
        StandInServer.instances.append(self)

    def run(self, sockets):
        self.events.append("run")
        self.sockets = list(sockets)


@pytest.fixture
def server(monkeypatch):
    StandInServer.instances = []
    monkeypatch.setattr(app.uvicorn, "Server", StandInServer)
    yield StandInServer.instances
    for instance in StandInServer.instances:
        for sock in instance.sockets:
            sock.close()


def bound_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(socket.SOMAXCONN)
    return sock


def test_callback_gets_address_with_real_port(server, monkeypatch, capsys):
    bound = bound_socket()
    actual_port = bound.getsockname()[1]
    events = []
    monkeypatch.setattr(app, "_bind_socket", lambda _port=None: bound)

    def on_ready(address):
        events.append(("ready", address, len(server)))

    app.serve([], on_ready=on_ready)

    assert events == [("ready", f"http://127.0.0.1:{actual_port}", 0)]
    assert capsys.readouterr().out == ""
    instance = server[0]
    assert instance.events == ["run"]
    assert instance.config.port == actual_port
    assert instance.sockets[0] is bound


def test_callback_gets_address_when_44331_is_taken(server):
    hold = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        try:
            hold.bind(("127.0.0.1", app.DASHBOARD_PORT_START))
            hold.listen(socket.SOMAXCONN)
        except OSError:
            pass
        seen = []
        app.serve([], on_ready=seen.append)
        assert len(seen) == 1
        instance = server[0]
        selected_port = instance.sockets[0].getsockname()[1]
        assert selected_port > app.DASHBOARD_PORT_START
        assert seen[0] == f"http://127.0.0.1:{selected_port}"
        assert instance.config.port == selected_port
    finally:
        hold.close()


def test_first_line_is_printed_without_callback(server, monkeypatch, capsys):
    bound = bound_socket()
    actual_port = bound.getsockname()[1]
    opened = []
    monkeypatch.setattr(app, "_bind_socket", lambda _port=None: bound)
    monkeypatch.setattr(app, "_offer_browser", lambda url, *_args: opened.append(url))

    app.serve([])

    assert capsys.readouterr().out == f"Serving Snodo dashboard at http://127.0.0.1:{actual_port}\n"
    assert opened == [f"http://127.0.0.1:{actual_port}"]


def test_browser_gets_the_page(server, monkeypatch):
    bound = bound_socket()
    actual_port = bound.getsockname()[1]
    opened = []
    monkeypatch.setattr(app, "_bind_socket", lambda _port=None: bound)
    monkeypatch.setattr(app, "_offer_browser", lambda url, *_args: opened.append(url))

    app.serve([], on_ready=lambda _address: None, page="#/now")

    assert opened == [f"http://127.0.0.1:{actual_port}#/now"]
