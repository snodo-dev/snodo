from textual.app import App
from textual.widgets import DataTable, Static

from snodo.dashboard.widgets.stats_view import StatsView


class StatsApp(App):
    def compose(self):
        yield StatsView()


def test_stats_view_renders_summary_daily_model_table_and_notes():
    async def check():
        async with StatsApp().run_test() as pilot:
            view = pilot.app.query_one(StatsView)
            view.update_data({
                "window_days": 7,
                "totals": {"calls": 1234, "input_tokens": 12000, "output_tokens": 3456,
                           "cache_hit_pct": 50, "cache_read_tokens": 9000, "cost": 1.2},
                "by_day": [{"date": "2026-12-08", "input_tokens": 100, "output_tokens": 50}],
                "models": [{"model": "model-a", "calls": 1234, "input_tokens": 12000,
                            "output_tokens": 3456, "cache_hit_pct": 50, "output_tokens_per_second": 12.34,
                            "median_call_seconds": 1.25, "first_token_seconds": None, "cost": 1.2,
                            "landed": 2, "first_try_rate": 0.5}],
                "notes": ["Timing note"],
            })
            summary = pilot.app.query_one("#stats-summary", Static).render()
            daily = pilot.app.query_one("#stats-daily", Static).render()
            table = pilot.app.query_one("#stats-models", DataTable)
            assert "1,234 calls · 12,000 input tokens · 3,456 output tokens · 50.0% cache hit rate · 1.20 cost" in str(summary)
            assert "Daily tokens" in str(daily) and "12-08" in str(daily) and "█" in str(daily) and "▓" in str(daily)
            assert table.columns["Calls"].label.justify == "right"
            assert table.columns["Input"].label.justify == "right"
            assert table.columns["Output"].label.justify == "right"
            assert table.row_count == 1
            row = table.get_row_at(0)
            assert row[0] == "model-a"
            assert tuple(cell.plain for cell in row[1:4]) == ("1,234", "12,000", "3,456")
            assert row[7].plain == "—"
            assert row[1].justify == "right"
            assert str(pilot.app.query_one("#stats-notes", Static).render().plain) == "Timing note"
    import asyncio
    asyncio.run(check())


def test_stats_view_empty_window_and_missing_cache_rate():
    async def check():
        async with StatsApp().run_test() as pilot:
            view = pilot.app.query_one(StatsView)
            view.update_data({"window_days": 30, "totals": {}, "models": [{"model": "empty"}], "by_day": [], "notes": []})
            assert "— cache hit rate" in str(pilot.app.query_one("#stats-summary", Static).render().plain)
            assert "No model usage recorded in the last 30 days." in str(
                pilot.app.query_one("#stats-daily", Static).render().plain)
            table = pilot.app.query_one("#stats-models", DataTable)
            assert tuple(cell.plain for cell in table.get_row_at(0)[1:]) == ("—",) * 10
    import asyncio
    asyncio.run(check())


def test_long_model_name_does_not_shift_numeric_columns():
    async def check():
        async with StatsApp().run_test() as pilot:
            view = pilot.app.query_one(StatsView)
            view.update_data({"models": [
                {"model": "model-" + "x" * 300, "calls": 1234, "input_tokens": 12000,
                 "output_tokens": 3456}], "totals": {}, "by_day": [], "notes": []})
            table = pilot.app.query_one("#stats-models", DataTable)
            assert tuple(cell.plain for cell in table.get_row_at(0)[1:4]) == ("1,234", "12,000", "3,456")
            assert table.get_row_at(0)[1].justify == "right"
    import asyncio
    asyncio.run(check())
