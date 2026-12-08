"""Pilot tests for the Now-first dashboard shell."""

import asyncio
from unittest.mock import patch

from textual.widgets import TabbedContent

from snodo.dashboard.now_app import NowApp


def _snapshot(name="plan-1"):
    return {
        "project": "demo", "generated_at": "2026-12-07T12:00:00+00:00",
        "header": {"label": "Idle", "detail": "No tasks are running"},
        "tiles": {}, "in_flight": [], "waiting": [], "outcomes": [],
        "plans": [{"name": name, "tasks": {"a": "completed"}}],
        "history": {"delivery": {}, "gates": {}},
    }


def test_now_app_mounts_and_switches_tabs(tmp_path):
    async def run():
        with patch("snodo.dashboard.now_app.build_snapshot", return_value=_snapshot()):
            app = NowApp(str(tmp_path))
            async with app.run_test() as pilot:
                await pilot.pause()
                tabs = app.query_one("#dashboard-tabs", TabbedContent)
                assert tabs.active == "now"
                for key, tab in (("2", "plans"), ("3", "history"), ("1", "now")):
                    await pilot.press(key)
                    await pilot.pause()
                    assert tabs.active == tab
    asyncio.run(run())


def test_freeze_keeps_new_snapshot_until_unfrozen(tmp_path):
    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(_snapshot("plan-1"))
            await pilot.press("space")
            await pilot.pause()
            app._snapshot_ready(_snapshot("plan-2"))
            assert app.query_one("#plans-table").get_row_at(0)[0] == "plan-1"
            await pilot.press("space")
            await pilot.pause()
            assert app.query_one("#plans-table").get_row_at(0)[0] == "plan-2"
    asyncio.run(run())


def test_refresh_failure_and_quit(tmp_path):
    async def run():
        with patch("snodo.dashboard.now_app.build_snapshot", return_value=_snapshot("plan-1")):
            app = NowApp(str(tmp_path))
            async with app.run_test() as pilot:
                await pilot.pause()
                app._snapshot_ready(_snapshot("plan-1"))
                app._snapshot_failed(RuntimeError("offline"))
                assert app.query_one("#plans-table").get_row_at(0)[0] == "plan-1"
                await pilot.press("q")
                await pilot.pause()
                assert not app.is_running
    asyncio.run(run())
