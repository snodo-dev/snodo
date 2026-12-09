import asyncio
from datetime import datetime, timedelta, timezone

from textual.app import App, ComposeResult

from snodo.dashboard.widgets.summary import HistoryView, PlansTable


class _Host(App):
    def __init__(self, widgets):
        super().__init__()
        self.widgets = widgets

    def compose(self) -> ComposeResult:
        yield from self.widgets


def test_plans_table_updates_keeps_cursor_and_filters():
    async def run():
        async with _Host([PlansTable()]).run_test() as pilot:
            table = pilot.app.query_one(PlansTable)
            table.update([{"name": "alpha", "tasks": {"a": "completed"}}, {"name": "beta", "tasks": {"b": "pending"}}])
            await pilot.pause()
            table.move_cursor(row=1)
            table.update([{"name": "alpha", "tasks": {"a": "completed"}}, {"name": "beta", "tasks": {"b": "completed"}}])
            await pilot.pause()
            assert table.row_count == 2
            assert table.get_row_at(1)[1].endswith("1/1")
            assert table.cursor_row == 1
            table.filter("alpha")
            await pilot.pause()
            assert table.row_count == 1
            assert table.get_row_at(0)[0] == "alpha"
    asyncio.run(run())


def test_history_updates_and_empty_case():
    async def run():
        view = HistoryView()
        async with _Host([view]).run_test() as pilot:
            view.update({})
            await pilot.pause()
            assert "No history yet" in view.render().plain
            view.update({"delivery": {"landed": 3, "median_flow_seconds": None, "first_try_rate": .5, "efficiency": None}, "gates": {"by_validator": [{"validator": "tests", "count": 2}], "records": [{"time": "now", "task_id": "task-1", "stopping_validator": "tests", "outcome": "sent_back"}]}})
            await pilot.pause()
            rendered = view.render().plain
            assert "3" in rendered and "tests" in rendered and "task-1" in rendered
            assert "—" in rendered
    asyncio.run(run())


def test_plans_table_renders_snapshot_fields_and_filters_queue():
    async def run():
        async with _Host([PlansTable()]).run_test() as pilot:
            table = pilot.app.query_one(PlansTable)
            table.update([{
                "name": "alpha", "tasks_completed": 2, "tasks_total": 3,
                "delivery": "in_main", "queue": "nightly", "updated_at": datetime.now(timezone.utc).isoformat(),
            }])
            await pilot.pause()
            assert [column.label.plain for column in table.columns.values()] == ["Plan", "Progress", "Delivery", "Queue", "Last updated"]
            row = table.get_row_at(0)
            assert row[1].endswith("2/3")
            assert row[2] == "in main"
            assert row[3] == "nightly"
            assert row[4] == "just now"
            table.filter("nightly")
            await pilot.pause()
            assert table.row_count == 1
            table.update([{"name": "beta", "tasks": {"a": "completed"}, "delivery": "not_in_main", "queue": None, "last_updated": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()}])
            table.filter("")
            await pilot.pause()
            row = table.get_row_at(0)
            assert row[1].endswith("1/1")
            assert row[2] == "not in main"
            assert row[3].plain == "—"
            assert row[4] == "3h ago"
            table.update([{"name": "empty", "tasks_completed": 0, "tasks_total": 0, "delivery": "no_branch"}])
            await pilot.pause()
            row = table.get_row_at(0)
            assert row[1].endswith("0/0")
            assert row[2].plain == "—"
            assert row[4].plain == "—"
    asyncio.run(run())


def test_relative_age_formats_days_and_old_dates():
    from snodo.dashboard.widgets.summary import _relative_age

    now = datetime.now(timezone.utc)
    assert _relative_age((now - timedelta(days=2)).isoformat()) == "2d ago"
    old = now - timedelta(days=40)
    assert _relative_age(old.isoformat()) == old.strftime("%b %-d")
