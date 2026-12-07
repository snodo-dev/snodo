import asyncio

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
