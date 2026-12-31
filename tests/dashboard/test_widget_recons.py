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
                {"id": "old", "query": "older query", "status": "done", "agent_count": 2, "agents_done": 2, "age_seconds": 90},
                {"id": "new", "query": "search index", "status": "running", "agent_count": 3, "agents_done": 1, "age_seconds": 65},
            ])
            assert table.display
            assert table.get_row_at(0) == ["new", "running", "1 of 3", "1:05", "search index"]
            table.move_cursor(row=0, animate=False)
            assert table.selected_recon_id == "new"
            table.update([
                {"id": "new", "query": "search index updated", "status": "running", "agent_count": 3, "agents_done": 2, "age_seconds": 3725},
                {"id": "old", "query": "older query", "status": "done", "agent_count": 2, "agents_done": 2, "age_seconds": 92},
            ])
            assert table.selected_recon_id == "new"
            assert table.get_row_at(0)[2:] == ["2 of 3", "1:02:05", "search index updated"]
            table.filter("older")
            assert table.row_count == 1
            assert table.get_row_at(0)[0] == "old"
            table.update([])
            assert table.row_count == 0
            assert not table.display

    asyncio.run(run())


def test_recons_legacy_age_and_summary_fallbacks():
    async def run():
        async with _Host().run_test() as pilot:
            await pilot.pause()
            table = pilot.app.query_one("#recons", ReconsTable)
            table.update([{"id": "legacy", "summary": "a  legacy\nquery", "status": "running", "age": 65}])
            assert table.get_row_at(0)[3:] == ["1:05", "a legacy query"]

    asyncio.run(run())


def test_review_rows_render_and_select_next_to_recons():
    async def run():
        async with _Host().run_test() as pilot:
            await pilot.pause()
            table = pilot.app.query_one("#recons", ReconsTable)
            table.update([
                {"id": "recon-1", "query": "Find risks", "status": "complete",
                 "agent_count": 2, "agents_done": 2, "age_seconds": 90},
                {"id": "review_abc123", "query": "Review aaaaaaa..bbbbbbb · 2 findings",
                 "status": "running", "agent_count": 3, "agents_done": 1, "age_seconds": 5},
            ])
            assert table.get_row_at(0) == [
                "review_abc123", "running", "1 of 3", "0:05",
                "Review aaaaaaa..bbbbbbb · 2 findings",
            ]
            table.move_cursor(row=0, animate=False)
            assert table.selected_recon_id == "review_abc123"
            assert table.selected_recon["query"].endswith("2 findings")
            table.filter("review")
            assert table.row_count == 1

    asyncio.run(run())
