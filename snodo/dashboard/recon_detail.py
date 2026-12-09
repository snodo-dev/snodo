"""Read-only detail view for a recon and its agent answers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Footer, Markdown, Static


class ReconDetailScreen(ModalScreen[None]):
    """Show the question and each agent's result as rendered Markdown."""

    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    ReconDetailScreen { layout: vertical; }
    #recon-detail-header { height: auto; padding: 1; background: $surface; }
    #recon-detail-content { height: 1fr; padding: 0 1; }
    #recon-detail-keys { height: 1; padding: 0 1; color: $text-muted; }
    .recon-agent-title { margin-top: 1; color: $primary; text-style: bold; }
    """

    def __init__(self, recon_id: str, project_root: str | Path) -> None:
        super().__init__()
        self.recon_id = recon_id
        self.project_root = Path(project_root)
        self.state: dict[str, Any] = {}
        self.results: list[dict[str, Any]] = []
        directory = self.project_root / ".snodo" / "recons" / recon_id
        try:
            value = json.loads((directory / "state.json").read_text(encoding="utf-8"))
            if isinstance(value, dict):
                self.state = value
        except (OSError, ValueError):
            pass
        try:
            value = json.loads((directory / "results.json").read_text(encoding="utf-8"))
            if isinstance(value, list):
                self.results = [item for item in value if isinstance(item, dict)]
        except (OSError, ValueError):
            pass

    @property
    def _agent_total(self) -> int:
        agents = self.state.get("agents")
        return len(agents) if isinstance(agents, list) else len(self.results)

    @property
    def _age(self) -> str:
        value = self.state.get("created_at")
        try:
            created = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            seconds = max(0, int((datetime.now(timezone.utc) - created.astimezone(timezone.utc)).total_seconds()))
            return f"{seconds}s"
        except (TypeError, ValueError):
            return "—"

    def compose(self) -> ComposeResult:
        status = str(self.state.get("status") or "unknown")
        total = self._agent_total
        yield Static(
            f"Recon: {self.recon_id}  ·  Status: {status}  ·  Agents: {len(self.results)} of {total}  ·  Age: {self._age}"
            + (f"\nLog: snodo logs {self.recon_id} --watch" if status == "running" else ""),
            id="recon-detail-header",
        )
        with VerticalScroll(id="recon-detail-content"):
            yield Static("Question", classes="recon-agent-title")
            yield Markdown(str(self.state.get("query") or "(No question recorded)"))
            for index, result in enumerate(self.results):
                agent = str(result.get("agent") or f"Agent {index + 1}")
                yield Static(agent, classes="recon-agent-title")
                error = result.get("error")
                if error:
                    yield Static(f"Failed: {error}")
                else:
                    answer = result.get("result")
                    yield Markdown(str(answer) if answer is not None else "(No answer recorded)")
            if status == "running":
                completed = {str(item.get("agent")) for item in self.results}
                agents = self.state.get("agents")
                pending = [str(agent) for agent in agents if str(agent) not in completed] if isinstance(agents, list) else []
                for agent in pending:
                    yield Static(agent, classes="recon-agent-title")
                    yield Static("Running…")
        yield Static("Esc close  ·  ↑/↓ scroll", id="recon-detail-keys")
        yield Footer()

    def action_close(self) -> None:
        self.dismiss()
