"""Tests for the unmounted Delivery chart widgets."""

import asyncio
from datetime import date

from rich.text import Text
from textual.app import App, ComposeResult

from snodo.dashboard.widgets.delivery_charts import (
    LandedPerDay,
    VelocityByWeek,
    render_landed_per_day,
    render_velocity,
)


def test_landed_chart_aligns_counts_and_highlights_today():
    chart = render_landed_per_day(
        [{"date": "2026-12-09", "landed": 3}, {"date": "2026-12-08", "landed": 0}],
        50,
        date(2026, 12, 9),
    )
    assert isinstance(chart, Text)
    lines = chart.split("\n")
    assert len(lines) == 2
    assert lines[0].plain.endswith("3")
    assert lines[1].plain.endswith("0")
    assert lines[0].spans and any("bold" in str(span.style) for span in lines[0].spans)
    assert "█" not in lines[1].plain


def test_velocity_chart_has_week_rows_and_complete_colored_legend():
    chart = render_velocity([{"week_start": "2026-12-07", "feature": 2, "defect": 1}], 60)
    assert len(chart.split("\n")) == 2
    assert "2026-12-07" in chart.plain
    legend = chart.plain.splitlines()[1]
    for kind in ("feature", "defect", "debt", "risk", "unclassified"):
        assert kind in legend
    assert len(chart.spans) >= 5


def test_empty_charts_explain_missing_landings():
    assert render_landed_per_day([], 40).plain == "No landings in this window"
    assert render_velocity([], 40).plain == "No landings in this window"


class _App(App):
    def compose(self) -> ComposeResult:
        yield LandedPerDay()
        yield VelocityByWeek()


def test_both_charts_mount_and_update_data():
    async def run():
        app = _App()
        async with app.run_test() as pilot:
            app.query_one(LandedPerDay).update_data(
                {"landed_by_day": [{"date": date.today().isoformat(), "landed": 2}]}
            )
            app.query_one(VelocityByWeek).update_data(
                {"by_week": [{"week_start": "2026-12-07", "feature": 2}]}
            )
            await pilot.pause()
            assert "2" in app.query_one(LandedPerDay).render().plain
            assert "feature" in app.query_one(VelocityByWeek).render().plain

    asyncio.run(run())
