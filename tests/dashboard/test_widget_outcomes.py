"""Pilot tests for recent outcomes and operator waiting widgets."""

import asyncio

from textual.app import App, ComposeResult
from textual.containers import Vertical

from snodo.dashboard.widgets.outcomes import OutcomesTable, WaitingStrip


class _Host(App):
    def compose(self) -> ComposeResult:
        with Vertical():
            yield OutcomesTable(id="outcomes")
            yield WaitingStrip(id="waiting")


def _outcome(task_id: str, timestamp: float, outcome: str = "completed") -> dict:
    return {
        "time": timestamp, "task_id": task_id, "plan": None,
        "outcome": outcome, "validator": None,
        "duration_seconds": 65, "cost": None,
    }


def test_outcomes_update_adds_and_removes_rows_preserving_cursor():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            await pilot.pause()
            table = app.query_one("#outcomes", OutcomesTable)
            table.update([_outcome("task-a", 1), _outcome("task-b", 2, "failed")])
            assert table.row_count == 2
            table.move_cursor(row=1, animate=False)
            selected = table._row_locations.get_key(table.cursor_row)
            table.update([_outcome("task-b", 2, "failed")])
            assert table.row_count == 1
            assert table.cursor_row == 0
            assert table._row_locations.get_key(table.cursor_row) == selected
            assert "failed" in str(table.get_row_at(0)[2])
            assert "✗" in str(table.get_row_at(0)[2])

    asyncio.run(run())


def test_waiting_strip_hides_empty_and_shows_count_and_hint():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            await pilot.pause()
            strip = app.query_one("#waiting", WaitingStrip)
            assert not strip.display
            strip.update([{"task_id": "a", "label": "Approve change", "waited_seconds": 4}])
            assert strip.display
            assert "1 waiting" in strip.render().plain
            assert "Approve change" in strip.render().plain
            assert "Enter opens it" in strip.render().plain
            strip.update([])
            assert not strip.display

    asyncio.run(run())


def test_outcomes_filter_hides_nonmatching_and_restores_rows():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            await pilot.pause()
            table = app.query_one("#outcomes", OutcomesTable)
            table.update([_outcome("alpha", 10), _outcome("beta", 20, "failed")])
            table.filter("beta")
            assert table.row_count == 1
            assert "beta" in str(table.get_row_at(0)[1])
            table.filter("")
            assert table.row_count == 2

    asyncio.run(run())


def test_waiting_strip_shows_label_and_time_in_stop_order():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            await pilot.pause()
            strip = app.query_one("#waiting", WaitingStrip)
            strip.update([
                {"task_id": "c", "label": "Stopped, being sorted out", "waited_seconds": 300},
                {"task_id": "b", "label": "Stopped, not picked up", "waited_seconds": 7200},
                {"task_id": "a", "label": "Needs you", "waited_seconds": 60},
            ])
            plain = strip.render().plain
            assert plain.index("Needs you") < plain.index("Stopped, not picked up")
            assert plain.index("Stopped, not picked up") < plain.index("Stopped, being sorted out")
            assert "1m00s" in plain
            assert "2h00m" in plain
            assert "5m00s" in plain

    asyncio.run(run())
