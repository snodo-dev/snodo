"""Read-only terminal view of orchestrator mail snapshots."""

from __future__ import annotations

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import DataTable, Static


def _age(seconds: Any) -> str:
    try:
        value = max(0, int(float(seconds)))
    except (TypeError, ValueError, OverflowError):
        return "—"
    for size, suffix in ((86400, "d"), (3600, "h"), (60, "m")):
        if value >= size:
            return f"{value // size}{suffix} ago"
    return f"{value}s ago"


def _threads_text(threads: list[dict[str, Any]]) -> Text:
    lines = []
    for thread in sorted(threads, key=lambda item: str(item.get("last_message_at") or ""), reverse=True):
        participants = thread.get("participants") or []
        names = [str(p.get("name") or p.get("id") or "—") if isinstance(p, dict) else str(p)
                 for p in participants]
        messages = thread.get("messages") or []
        lines.append(f"{' ↔ '.join(names) or 'Thread'} · {len(messages)} messages · {thread.get('unread', 0)} unread")
        for message in sorted(messages, key=lambda item: str(item.get("sent_at") or "")):
            sender = message.get("from") or {}
            name = sender.get("name") or "—"
            project = sender.get("project_name") or ""
            label = f"{name} ({project})" if project else str(name)
            text = " ".join(str(message.get("text") or "").splitlines())
            if len(text) > 160:
                text = text[:159] + "…"
            lines.append(f"  {label} · {message.get('sent_at') or '—'} · {text}")
        lines.append("")
    return Text("\n".join(lines).rstrip())


class MailView(VerticalScroll):
    """Display a supplied mail snapshot without modifying it."""

    DEFAULT_CSS = "MailView { height: 1fr; } MailView DataTable { height: auto; min-height: 3; }"

    def compose(self) -> ComposeResult:
        yield Static("", id="mail-notice")
        yield Static("Orchestrators", id="mail-heading")
        yield DataTable(id="mail-orchestrators", cursor_type="none")
        yield Static("", id="mail-threads")

    def on_mount(self) -> None:
        self.query_one("#mail-orchestrators", DataTable).add_columns("Name", "Project", "Last seen")

    def update_message(self, text: str) -> None:
        """Display a loading or error message instead of the snapshot."""
        if not self.is_mounted:
            return
        self.query_one("#mail-notice", Static).update(Text(str(text)))
        for widget in list(self.children)[1:]:
            widget.display = False

    def update(self, data: dict[str, Any]) -> None:
        """Render a mail snapshot supplied by the caller."""
        if not self.is_mounted:
            return
        for widget in self.children:
            widget.display = True
        self.query_one("#mail-notice", Static).update(Text(str(data.get("notice") or "")))
        table = self.query_one("#mail-orchestrators", DataTable)
        table.clear()
        orchestrators = data.get("orchestrators") or []
        threads = data.get("threads") or []
        for orchestrator in orchestrators:
            table.add_row(Text(str(orchestrator.get("name") or "—")),
                          Text(str(orchestrator.get("project_name") or "—")),
                          Text(_age(orchestrator.get("seconds_since_seen"))))
        content = _threads_text(threads)
        if not orchestrators and not threads:
            content = Text("No orchestrator has registered yet.")
        self.query_one("#mail-threads", Static).update(content)
