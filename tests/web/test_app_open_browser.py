import io
import threading
from unittest.mock import Mock

import pytest

from snodo.web import app


URL = "http://127.0.0.1:44331"


class Stream(io.StringIO):
    def __init__(self, value="", *, terminal=True):
        super().__init__(value)
        self.terminal = terminal

    def isatty(self):
        return self.terminal


@pytest.fixture
def threads(monkeypatch):
    created = []
    real_thread = threading.Thread

    def make_thread(*args, **kwargs):
        thread = real_thread(*args, **kwargs)
        created.append(thread)
        return thread

    monkeypatch.setattr(app.threading, "Thread", make_thread)
    return created


def finish(threads):
    assert len(threads) == 1
    assert threads[0].daemon
    threads[0].join(timeout=2)
    assert not threads[0].is_alive()


@pytest.mark.parametrize("input_tty,output_tty", [(False, True), (True, False), (False, False)])
def test_noninteractive_does_nothing(threads, input_tty, output_tty):
    output = Stream(terminal=output_tty)
    opener = Mock()
    app._offer_browser(URL, Stream("\n", terminal=input_tty), output, opener)
    assert output.getvalue() == ""
    assert not threads
    opener.assert_not_called()


def test_enter_opens_browser(threads):
    output = Stream()
    opener = Mock(return_value=True)
    app._offer_browser(URL, Stream("\n"), output, opener)
    finish(threads)
    assert output.getvalue() == "Press Enter to open it in your browser (Ctrl+C stops the server).\n"
    opener.assert_called_once_with(URL)


def test_eof_does_not_open_browser(threads):
    output = Stream()
    opener = Mock()
    app._offer_browser(URL, Stream(), output, opener)
    finish(threads)
    opener.assert_not_called()
    assert "could not be opened" not in output.getvalue()


@pytest.mark.parametrize("raises", [False, True])
def test_open_failure_is_reported(threads, raises):
    output = Stream()
    opener = Mock(side_effect=RuntimeError("failed")) if raises else Mock(return_value=False)
    app._offer_browser(URL, Stream("\n"), output, opener)
    finish(threads)
    opener.assert_called_once_with(URL)
    assert "could not be opened" in output.getvalue()
    assert URL in output.getvalue()
