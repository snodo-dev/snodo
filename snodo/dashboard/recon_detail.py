"""Read-only detail view for a recon and its agent answers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any

from rich.text import Text
from textual import work

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Footer, Markdown, RichLog, Static


class ReconDetailScreen(ModalScreen[None]):
    """Show the question and each agent's result as rendered Markdown."""

    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    ReconDetailScreen { layout: vertical; }
    #recon-detail-header { height: auto; padding: 1; background: $surface; }
    #recon-detail-log { height: 10; border: round $primary; }
    #recon-detail-content { height: 1fr; padding: 0 1; }
    #recon-detail-keys { height: 1; padding: 0 1; color: $text-muted; }
    .recon-agent-title { margin-top: 1; color: $primary; text-style: bold; }
    """

    def __init__(self, recon_id: str, project_root: str | Path,
                 command_runner: Callable[..., subprocess.Popen] | None = None) -> None:
        super().__init__()
        self.recon_id = recon_id
        self.project_root = Path(project_root)
        self.state: dict[str, Any] = {}
        self.results: list[dict[str, Any]] = []
        self.command_runner = command_runner or subprocess.Popen
        self._process = None
        self._log_worker = None
        self._refresh_timer = None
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
            hours, remainder = divmod(seconds, 3600)
            minutes, secs = divmod(remainder, 60)
            return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"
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
        if status == "running":
            yield RichLog(id="recon-detail-log", wrap=True, max_lines=3000, markup=False)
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

    def on_mount(self) -> None:
        if self.state.get("status") == "running":
            self._log_worker = self._follow(self.recon_id)
            self._refresh_timer = self.set_interval(3, self._refresh_results)

    def _read_results(self) -> list[dict[str, Any]]:
        path = self.project_root / ".snodo" / "recons" / self.recon_id / "results.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
        except (OSError, ValueError):
            return self.results

    def _refresh_results(self) -> None:
        self.results = self._read_results()
        self._render_results()
        try:
            state_path = self.project_root / ".snodo" / "recons" / self.recon_id / "state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                self.state = state
            if self.state.get("status") != "running" and self._refresh_timer is not None:
                self._refresh_timer.stop()
                self._refresh_timer = None
        except (OSError, ValueError):
            pass

    def _render_results(self) -> None:
        content = self.query_one("#recon-detail-content", VerticalScroll)
        content.remove_children()
        content.mount(Static("Question", classes="recon-agent-title"),
                      Markdown(str(self.state.get("query") or "(No question recorded)")))
        for index, result in enumerate(self.results):
            agent = str(result.get("agent") or f"Agent {index + 1}")
            content.mount(Static(agent, classes="recon-agent-title"))
            error = result.get("error")
            if error:
                content.mount(Static(f"Failed: {error}"))
            else:
                answer = result.get("result")
                content.mount(Markdown(str(answer) if answer is not None else "(No answer recorded)"))
        if self.state.get("status") == "running":
            completed = {str(item.get("agent")) for item in self.results}
            agents = self.state.get("agents")
            pending = [str(agent) for agent in agents if str(agent) not in completed] if isinstance(agents, list) else []
            for agent in pending:
                content.mount(Static(agent, classes="recon-agent-title"), Static("Running…"))

    @work(thread=True, exclusive=True, group="recon-log", exit_on_error=False)
    def _follow(self, recon_id: str) -> None:
        from textual.worker import get_current_worker
        worker = get_current_worker()
        executable = shutil.which("snodo")
        command = [executable, "logs", recon_id, "--watch"] if executable else [sys.executable, "-m", "snodo", "logs", recon_id, "--watch"]
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        try:
            self._process = self.command_runner(command, cwd=str(self.project_root), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            for line in self._process.stdout:
                if worker.is_cancelled:
                    self._process.terminate()
                    return
                self.app.call_from_thread(self._write_log, line.rstrip("\n"))
            code = self._process.wait()
            if code and not worker.is_cancelled:
                self.app.call_from_thread(self._write_log, f"snodo logs exited with status {code}")
        except Exception as exc:
            if not worker.is_cancelled:
                self.app.call_from_thread(self._write_log, str(exc))

    def _write_log(self, line: str) -> None:
        log = self.query_one("#recon-detail-log", RichLog)
        at_end = log.scroll_y >= log.max_scroll_y
        log.write(Text.from_ansi(line))
        if at_end:
            log.scroll_end(animate=False)

    def action_close(self) -> None:
        if self._refresh_timer is not None:
            self._refresh_timer.stop()
        if self._log_worker is not None:
            self._log_worker.cancel()
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
        self.dismiss()
