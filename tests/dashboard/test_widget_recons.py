"""Behavior checks for the Now recon table."""

import asyncio

from textual.app import App, ComposeResult

from snodo.dashboard.widgets.recons import ReconsTable


class _Host(App):
    def compose(self) -> ComposeResult:
        yield ReconsTable(id="recons")


def test_recons_render_empty_filter_and_preserve_selection():
    async def run():
        async with _Host().run_test() as pilot:
            await pilot.pause()
            table = pilot.app.query_one("#recons", ReconsTable)
            assert table.row_count == 0
            assert not table.display
            table.update([
                {"id": "old", "summary": "older query", "status": "done", "agent_count": 2, "agents_done": 2, "age": 90},
                {"id": "new", "summary": "search index", "status": "running", "agent_count": 3, "agents_done": 1, "age": 10},
            ])
            assert table.display
            assert table.get_row_at(0) == ["new", "running", "1 of 3", "10", "search index"]
            table.move_cursor(row=0, animate=False)
            assert table.selected_recon_id == "new"
            table.update([
                {"id": "new", "summary": "search index updated", "status": "running", "agent_count": 3, "agents_done": 2, "age": 12},
                {"id": "old", "summary": "older query", "status": "done", "agent_count": 2, "agents_done": 2, "age": 92},
            ])
            assert table.selected_recon_id == "new"
            assert table.get_row_at(0)[2] == "2 of 3"
            table.filter("older")
            assert table.row_count == 1
            assert table.get_row_at(0)[0] == "old"
            table.update([])
            assert table.row_count == 0
            assert not table.display

    asyncio.run(run())
