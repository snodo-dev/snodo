from __future__ import annotations

from types import SimpleNamespace

from snodo.dashboard import browser_link


def test_first_open_starts_once_and_second_open_reuses(monkeypatch):
    started = []
    opened = []
    server = SimpleNamespace(should_exit=False)
    thread = SimpleNamespace()

    def start():
        started.append(True)
        return server, thread, "http://127.0.0.1:44331"

    monkeypatch.setattr(browser_link, "_start_server", start)
    monkeypatch.setattr(browser_link.webbrowser, "open", lambda address: opened.append(address) or True)
    link = browser_link.BrowserLink()

    assert link.open() is None
    assert link.open() is None
    assert len(started) == 1
    assert opened == ["http://127.0.0.1:44331"] * 2


def test_stop_is_safe_twice(monkeypatch):
    server = SimpleNamespace(should_exit=False)
    monkeypatch.setattr(
        browser_link,
        "_start_server",
        lambda: (server, None, "http://127.0.0.1:44331"),
    )
    monkeypatch.setattr(browser_link.webbrowser, "open", lambda _address: True)
    link = browser_link.BrowserLink()

    assert link.open() is None
    link.stop()
    link.stop()
    assert server.should_exit is True


def test_start_failure_returns_message(monkeypatch):
    def fail():
        raise RuntimeError("no free port")

    monkeypatch.setattr(browser_link, "_start_server", fail)
    link = browser_link.BrowserLink()

    assert "no free port" in link.open()
