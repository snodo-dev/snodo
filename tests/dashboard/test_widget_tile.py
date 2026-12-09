"""Behavior tests for the terminal dashboard's compact summary widgets."""

import asyncio

from textual.app import App, ComposeResult
from textual.widgets import Sparkline, Static

from snodo.dashboard.widgets.tile import MetricTile, StateChip


class _WidgetApp(App):
    def compose(self) -> ComposeResult:
        yield StateChip({"label": "Idle", "detail": "No tasks are running"}, id="state")
        yield MetricTile("Landed", {"value": 2, "note": "this week"}, id="landed")


def _plain(widget):
    rendered = widget.render()
    return rendered.plain if hasattr(rendered, "plain") else str(rendered)


def test_state_chip_updates_text_without_replacing_children():
    async def run():
        app = _WidgetApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            chip = app.query_one("#state", StateChip)
            label = chip.query_one("#state-label", Static)
            detail = chip.query_one("#state-detail", Static)
            chip.update({"label": "Running", "detail": "1 task in flight"})
            chip.update({"label": "Waiting on you", "detail": "2 tasks need attention"})
            assert chip.query_one("#state-label") is label
            assert chip.query_one("#state-detail") is detail
            assert "Waiting on you" in _plain(label)
            assert "2 tasks need attention" in _plain(detail)
            assert "waiting" in chip.classes

    asyncio.run(run())


def test_metric_tile_updates_values_and_sparkline_in_place():
    async def run():
        app = _WidgetApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            tile = app.query_one("#landed", MetricTile)
            value = tile.query_one("#tile-value", Static)
            note = tile.query_one("#tile-note", Static)
            sparkline = tile.query_one("#tile-sparkline", Sparkline)
            tile.update({"value": 3, "note": "updated"}, [{"hour": "10", "landed": 1}])
            tile.update({"value": None, "note": None}, [{"hour": "11", "landed": 4}])
            assert tile.query_one("#tile-value") is value
            assert tile.query_one("#tile-note") is note
            assert tile.query_one("#tile-sparkline") is sparkline
            assert "—" in _plain(value)
            assert "—" in _plain(note)
            assert list(sparkline.data) == [4]

    asyncio.run(run())


def test_metric_tile_formats_first_try_and_cost_for_display():
    async def run():
        class _MetricsApp(App):
            def compose(self) -> ComposeResult:
                yield MetricTile("First try", {"value": 77.41935483870968, "note": ""}, id="first-try")
                yield MetricTile("Cost", {"value": 0.9689515986, "note": ""}, id="cost")
                yield MetricTile("First try", {"value": 100, "note": ""}, id="whole")
                yield MetricTile("Cost", {"value": None, "note": "missing"}, id="missing")

        app = _MetricsApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            first_try = app.query_one("#first-try", MetricTile)
            cost = app.query_one("#cost", MetricTile)
            whole = app.query_one("#whole", MetricTile)
            missing = app.query_one("#missing", MetricTile)
            first_try.update({"value": 77.41935483870968, "note": ""})
            cost.update({"value": 0.9689515986, "note": ""})
            whole.update({"value": 100, "note": ""})
            missing.update({"value": None, "note": "missing"})
            assert _plain(first_try.query_one("#tile-value", Static)) == "77.42%"
            assert _plain(cost.query_one("#tile-value", Static)) == "0.97"
            assert _plain(whole.query_one("#tile-value", Static)) == "100%"
            assert "—" in _plain(missing.query_one("#tile-value", Static))
            assert _plain(missing.query_one("#tile-note", Static)) == "missing"

    asyncio.run(run())
