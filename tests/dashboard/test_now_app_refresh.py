"""Regression tests for real terminal dashboard snapshot refresh workers."""

import asyncio
import threading

from textual.widgets import Static

from snodo.dashboard.now_app import NowApp


def _snapshot(label):
    return {
        "generated_at": "2026-12-07T12:00:00+00:00",
        "header": {"label": label}, "tiles": {}, "in_flight": [],
        "waiting": [], "outcomes": [], "plans": [],
        "history": {"delivery": {}, "gates": {}},
    }


async def _until(pilot, predicate):
    for _ in range(100):
        if predicate():
            return
        await pilot.pause(0.02)
    assert predicate()


def test_slow_refresh_is_applied_without_overlapping_tick(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []

    def build(root):
        calls.append(root)
        started.set()
        assert release.wait(3)
        return _snapshot("finished")

    monkeypatch.setattr("snodo.dashboard.now_app.build_snapshot", build)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await _until(pilot, started.is_set)
            await pilot.pause(2.1)  # let the real two-second interval tick
            assert len(calls) == 1
            release.set()
            await _until(pilot, lambda: app.snapshot.get("header", {}).get("label") == "finished")
            assert "Updated" in app.query_one("#dashboard-status", Static).render().plain
    asyncio.run(run())


def test_project_switch_stales_old_slow_refresh_and_starts_new(tmp_path, monkeypatch):
    roots = [tmp_path / "one", tmp_path / "two"]
    old_started, release_old, new_started = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def build(root):
        calls.append(root)
        if root == str(roots[0]):
            old_started.set()
            assert release_old.wait(3)
            return _snapshot("old")
        new_started.set()
        return _snapshot("new")

    monkeypatch.setattr("snodo.dashboard.now_app.build_snapshot", build)

    async def run():
        app = NowApp(project_roots=[str(root) for root in roots])
        async with app.run_test() as pilot:
            await _until(pilot, old_started.is_set)
            await pilot.press("p")
            await _until(pilot, new_started.is_set)
            await _until(pilot, lambda: app.snapshot.get("header", {}).get("label") == "new")
            release_old.set()
            await pilot.pause(0.1)
            assert app.snapshot["header"]["label"] == "new"
            assert calls == [str(roots[0]), str(roots[1])]
    asyncio.run(run())


def test_failed_refresh_allows_next_refresh(tmp_path, monkeypatch):
    calls = 0
    failed = threading.Event()

    def build(root):
        nonlocal calls
        calls += 1
        if calls == 1:
            failed.set()
            raise RuntimeError("offline")
        return _snapshot("recovered")

    monkeypatch.setattr("snodo.dashboard.now_app.build_snapshot", build)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await _until(pilot, failed.is_set)
            await _until(pilot, lambda: not app._refreshing)
            app._request_snapshot()
            await _until(pilot, lambda: app.snapshot.get("header", {}).get("label") == "recovered")
            assert calls == 2
    asyncio.run(run())


def test_quit_does_not_wait_for_blocked_refresh(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    request_threads = []
    thread_errors = []
    original_start = NowApp._start_background_request

    def start_request(app, target, *args):
        thread = original_start(app, target, *args)
        request_threads.append(thread)
        return thread

    def build(root):
        started.set()
        assert release.wait(3)
        return _snapshot("finished after quit")

    monkeypatch.setattr(NowApp, "_start_background_request", start_request)
    monkeypatch.setattr("snodo.dashboard.now_app.build_snapshot", build)
    old_excepthook = threading.excepthook
    threading.excepthook = lambda args: thread_errors.append(args.exc_value)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await _until(pilot, started.is_set)
            await pilot.press("q")
        assert len(request_threads) == 1
        assert request_threads[0].daemon
        release.set()
        request_threads[0].join(1)
        assert not request_threads[0].is_alive()
        assert thread_errors == []

    try:
        asyncio.run(run())
    finally:
        release.set()
        threading.excepthook = old_excepthook
