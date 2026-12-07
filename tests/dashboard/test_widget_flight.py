"""Pilot tests for stable in-flight plan rows."""

import asyncio

from textual.app import App, ComposeResult

from snodo.dashboard.widgets.flight import FlightTree


class _Host(App):
    def compose(self) -> ComposeResult:
        yield FlightTree(id="flight")


def _plan(tasks):
    return {"name": "build", "queue": "nightly", "elapsed_seconds": 12,
            "segments": [{"status": task["status"]} for task in tasks], "tasks": tasks}


def _task(task_id, status="running"):
    return {"id": task_id, "wave": 1, "status": status, "phase": "coding",
            "elapsed_seconds": 9, "note": None, "validators": []}


def test_flight_updates_add_remove_selection_and_filter():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            await pilot.pause()
            tree = app.query_one(FlightTree)
            tree.update([_plan([_task("alpha"), _task("beta")])])
            assert tree.row_count == 3
            tree.move_cursor(row=1, animate=False)
            selected_key = tree._row_locations.get_key(tree.cursor_row)
            tree.update([_plan([_task("alpha"), _task("gamma")])])
            assert tree.row_count == 3
            assert tree._row_locations.get_key(tree.cursor_row) == selected_key
            assert "task:build:beta" not in tree._row_keys
            assert "task:build:gamma" in tree._row_keys
            tree.filter("gamma")
            assert tree.row_count == 1
            assert "task:build:gamma" in tree._row_keys
            assert "task:build:alpha" not in tree._row_keys

    asyncio.run(run())
