import asyncio

from rich.text import Text
from textual.app import App
from textual.widgets import DataTable, Static

from snodo.dashboard.widgets.mail_view import MailView


class MailApp(App):
    def compose(self):
        yield MailView()


def test_mail_snapshot_is_literal_and_ordered():
    async def check():
        async with MailApp().run_test() as pilot:
            view = pilot.app.query_one(MailView)
            view.update({
                "notice": "Mail is read-only.",
                "orchestrators": [{"name": "[bold]Alice[/]", "project_name": "[red]One[/]",
                                   "seconds_since_seen": 180}],
                "threads": [
                    {"participants": ["Old"], "last_message_at": "2026-01-01", "unread": 0, "messages": []},
                    {"participants": ["Alice", "Bob"], "last_message_at": "2026-01-03", "unread": 1,
                     "messages": [
                         {"from": {"name": "Bob", "project_name": "Two"}, "sent_at": "2026-01-03",
                          "text": "[bold]literal[/]"},
                         {"from": {"name": "Alice", "project_name": "One"}, "sent_at": "2026-01-02",
                          "text": "x" * 200},
                     ]},
                ],
            })
            assert pilot.app.query_one("#mail-notice", Static).render().plain == "Mail is read-only."
            row = pilot.app.query_one("#mail-orchestrators", DataTable).get_row_at(0)
            assert [cell.plain for cell in row] == ["[bold]Alice[/]", "[red]One[/]", "3m ago"]
            assert all(isinstance(cell, Text) and not cell.spans for cell in row)
            content = pilot.app.query_one("#mail-threads", Static).render()
            assert "Alice ↔ Bob · 2 messages · 1 unread" in content.plain
            assert content.plain.index("Alice (One)") < content.plain.index("Bob (Two)")
            assert content.plain.index("Bob (Two)") < content.plain.index("Old ·")
            assert "[bold]literal[/]" in content.plain and "…" in content.plain
            assert not content.spans
    asyncio.run(check())


def test_mail_empty_and_loading_transition():
    async def check():
        async with MailApp().run_test() as pilot:
            view = pilot.app.query_one(MailView)
            view.update({"orchestrators": [], "threads": []})
            assert "No orchestrator has registered yet" in pilot.app.query_one("#mail-threads", Static).render().plain
            view.update_message("[bold]Loading[/]")
            assert pilot.app.query_one("#mail-notice", Static).render().plain == "[bold]Loading[/]"
            assert not pilot.app.query_one("#mail-orchestrators", DataTable).display
            view.update({"orchestrators": [], "threads": []})
            assert pilot.app.query_one("#mail-orchestrators", DataTable).display
    asyncio.run(check())
