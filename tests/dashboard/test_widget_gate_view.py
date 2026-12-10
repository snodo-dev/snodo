import asyncio

from textual.app import App, ComposeResult

from snodo.dashboard.widgets.gate_view import GateView, gate_row_key


class _Host(App):
    def compose(self) -> ComposeResult:
        yield GateView()


def test_gate_view_filters_toggles_and_preserves_selected_key():
    async def run():
        records = [
            {"time": "2026-12-09T10:00:00Z", "task_id": "action", "plan": "p", "stopping_validator": "tests", "resolution": "needs_action"},
            {"time": "2026-12-09T09:00:00Z", "task_id": "pending", "plan": "p", "resolution": "pending"},
            *[{"time": "2026-12-08T09:00:00Z", "task_id": f"done-{i}", "plan": "p", "resolution": "obsolete"} for i in range(3)],
        ]
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(GateView)
            view.update({"gates": {"records": records, "by_validator": [{"validator": "tests", "count": 2}]}})
            await pilot.pause()
            table = view.query_one("#gate-table")
            assert "Needs action: 1" in view.query_one("#gate-headline").render().plain
            assert table.row_count == 2
            assert "3 resolved or obsolete hidden" in view.query_one("#gate-hint").render().plain
            table.move_cursor(row=1, animate=False)
            assert view.selected_key() == "p:pending"
            view.update({"gates": {"records": records, "by_validator": []}})
            await pilot.pause()
            assert view.selected_key() == "p:pending"
            view.toggle_all()
            await pilot.pause()
            assert table.row_count == 5
            view.toggle_all()
            await pilot.pause()
            assert table.row_count == 2
            view.update({"gates": {"records": [], "by_validator": []}})
            await pilot.pause()
            assert "Nothing needs action" in view.query_one("#gate-headline").render().plain
    asyncio.run(run())


def test_gate_row_key_uses_table_fields_and_fallback():
    assert gate_row_key({"plan": "p", "task_id": "t"}) == "p:t"
    assert gate_row_key({"task_id": "standalone"}) == ":standalone"
    assert gate_row_key({"task": "not-the-table-task-field"}, 2) == "row:2"
