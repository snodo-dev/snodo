"""Behavior checks for the snapshot-driven Now view."""

import asyncio

from textual.app import App, ComposeResult

from snodo.dashboard.now_view import NowView
from snodo.dashboard.widgets.flight import FlightTree
from snodo.dashboard.widgets.outcomes import OutcomesTable
from snodo.dashboard.widgets.recons import ReconsTable
from snodo.dashboard.widgets.tile import MetricTile


class _Host(App):
    def __init__(self, view: NowView):
        super().__init__()
        self.view = view

    def compose(self) -> ComposeResult:
        yield self.view


def test_now_view_applies_full_snapshot_and_filters_in_place():
    view = NowView()
    snapshot = {
        "tiles": {
            "in_flight": {"value": 2, "note": "2 running"},
            "landed": {"value": 8, "note": "today"},
            "first_try": {"value": 75, "note": "3 of 4"},
            "cost": {"value": 1.25, "note": "today"},
        },
        "in_flight": [{"name": "plan-a", "tasks": [{"id": "task-a", "status": "running"}]}],
        "waiting": [{"label": "Review task"}],
        "outcomes": [{"task_id": "task-old", "outcome": "completed", "time": 1}],
        "recons": [{"id": "recon-1", "summary": "query", "status": "running", "agent_count": 2, "agents_done": 1, "age": 4}],
    }

    async def run():
        async with _Host(view).run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            view.apply(snapshot)
            flight = view.query_one("#now-flight", FlightTree)
            outcomes = view.query_one("#now-outcomes", OutcomesTable)
            assert flight.row_count == 2
            assert outcomes.row_count == 1
            recons = view.query_one("#now-recons", ReconsTable)
            assert recons.row_count == 1
            assert recons.selected_recon_id == "recon-1"
            assert "2" in str(view.query_one("#tile-in-flight", MetricTile).query_one("#tile-value").render())
            children = [view.query_one(f"#{name}") for name in (
                "tile-in-flight", "tile-landed", "tile-first-try", "tile-cost",
                "now-flight", "now-recons", "now-waiting", "now-outcomes",
            )]
            view.apply(snapshot)
            assert children == [view.query_one(f"#{name}") for name in (
                "tile-in-flight", "tile-landed", "tile-first-try", "tile-cost",
                "now-flight", "now-recons", "now-waiting", "now-outcomes",
            )]
            view.set_filter("not-here")
            assert flight.row_count == 0
            assert outcomes.row_count == 0
            assert recons.row_count == 0

    asyncio.run(run())


def test_now_view_tolerates_none_sections_and_wraps_tiles_narrowly():
    view = NowView()

    async def run():
        async with _Host(view).run_test(size=(60, 32)) as pilot:
            await pilot.pause()
            view.apply({"tiles": None, "in_flight": None, "recons": None, "waiting": None, "outcomes": None})
            assert view.query_one("#now-flight", FlightTree).row_count == 0
            assert view.query_one("#now-outcomes", OutcomesTable).row_count == 0
            grid = view.query_one("#now-tiles")
            assert grid.size.width == 60
            assert view.has_class("narrow")
            assert view.query_one("#tile-in-flight").size.width < grid.size.width

    asyncio.run(run())
