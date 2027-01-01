"""Tests for the one-at-a-time background getting-started worker."""

from __future__ import annotations

import threading
import time

from snodo.web.start_work import StartWork


def _wait_done(work: StartWork, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = work.view()
        if view is not None and not view["running"]:
            return view
        time.sleep(0.01)
    raise AssertionError(f"Timed out after {timeout}s waiting for start work to finish: {work.view()!r}")


def test_view_is_none_before_first_work_and_clear_hides_finished():
    work = StartWork()
    assert work.view() is None

    assert work.start("models", lambda progress: {"ok": True}) is True
    view = _wait_done(work)
    assert view == {
        "name": "models",
        "running": False,
        "lines": [],
        "result": {"ok": True},
        "error": None,
    }
    assert work.view() == view

    work.clear()
    assert work.view() is None


def test_progress_lines_are_visible_while_running_then_result_arrives():
    work = StartWork()
    release = threading.Event()
    reported = threading.Event()

    def job(progress):
        progress("checking first model")
        reported.set()
        assert release.wait(30), "Timed out waiting for work to be released"
        progress("checking second model")
        return {"ok": True, "models": 2}

    assert work.start("models", job) is True
    assert reported.wait(30), "Timed out waiting for work to report progress"
    running = work.view()
    assert running["name"] == "models"
    assert running["running"] is True
    assert running["lines"] == ["checking first model"]
    assert running["result"] is None
    assert running["error"] is None

    release.set()
    done = _wait_done(work)
    assert done["running"] is False
    assert done["lines"] == ["checking first model", "checking second model"]
    assert done["result"] == {"ok": True, "models": 2}
    assert done["error"] is None


def test_error_is_a_plain_sentence_and_new_work_can_start_after_it():
    work = StartWork()

    def bad_job(progress):
        progress("starting")
        raise RuntimeError("the provider refused the request")

    assert work.start("models", bad_job) is True
    view = _wait_done(work)
    assert view["running"] is False
    assert view["error"] == "the provider refused the request"
    assert view["result"] is None
    assert "Traceback" not in view["error"]
    assert "\n" not in view["error"]

    assert work.start("sign-in", lambda progress: {"url": "https://example.test"}) is True
    assert _wait_done(work)["result"] == {"url": "https://example.test"}


def test_second_start_is_refused_while_first_runs_and_starts_nothing():
    work = StartWork()
    release = threading.Event()
    second_called = []

    def first(progress):
        progress("working")
        assert release.wait(30), "Timed out waiting for work to be released"
        return {"which": "first"}

    def second(progress):
        second_called.append(True)
        return {"which": "second"}

    assert work.start("first", first) is True
    assert work.start("second", second) is False
    assert second_called == []
    view = work.view()
    assert view["name"] == "first"
    assert view["running"] is True

    release.set()
    assert _wait_done(work)["result"] == {"which": "first"}


def test_two_starts_at_the_same_moment_give_one_run():
    work = StartWork()
    start_barrier = threading.Barrier(3)
    release = threading.Event()
    calls = []
    calls_lock = threading.Lock()
    outcomes = []
    outcomes_lock = threading.Lock()

    def job(progress):
        with calls_lock:
            calls.append("called")
        assert release.wait(30), "Timed out waiting for work to be released"
        return {"ok": True}

    def start_once(name):
        start_barrier.wait()
        outcome = work.start(name, job)
        with outcomes_lock:
            outcomes.append(outcome)

    threads = [
        threading.Thread(target=start_once, args=("one",)),
        threading.Thread(target=start_once, args=("two",)),
    ]
    for thread in threads:
        thread.start()
    start_barrier.wait()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive(), "Timed out waiting for start thread to finish"

    assert sorted(outcomes) == [False, True]
    assert len(calls) <= 1
    release.set()
    _wait_done(work)
    assert calls == ["called"]


def test_keeps_only_the_last_twenty_lines():
    work = StartWork()

    def job(progress):
        for number in range(25):
            progress(f"line {number}")
        return {}

    assert work.start("many", job) is True
    view = _wait_done(work)
    assert len(view["lines"]) == 20
    assert view["lines"] == [f"line {number}" for number in range(5, 25)]


def test_planted_keys_never_appear_in_lines_result_or_error():
    secret = "sk-plantedsecretvalue123"
    work = StartWork()

    def job(progress):
        progress(f"using key {secret}")
        progress("header token=topsecretvalue")
        return {
            "message": f"used {secret}",
            "nested": {"api_key": "opaque-key-value"},
            "items": [f"again {secret}"],
            "safe": "ready",
        }

    assert work.start("models", job) is True
    view = _wait_done(work)
    rendered = repr(view)
    for hidden in (secret, "topsecretvalue", "opaque-key-value"):
        assert hidden not in rendered
    assert "[redacted]" in rendered
    assert view["result"]["safe"] == "ready"

    def bad_job(progress):
        progress(f"failing with {secret}")
        raise RuntimeError(f"failed with {secret}\nsecond line")

    assert work.start("sign-in", bad_job) is True
    view = _wait_done(work)
    assert secret not in repr(view)
    assert "\n" not in view["error"]
    assert "Traceback" not in view["error"]
    assert "[redacted]" in view["error"]


def test_worker_thread_is_daemon():
    work = StartWork()
    assert work.start(
        "daemon",
        lambda progress: {"daemon": threading.current_thread().daemon},
    ) is True
    assert _wait_done(work)["result"] == {"daemon": True}
