"""Prompt for a job or recon id to open in the terminal dashboard."""

from __future__ import annotations

import re
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static


class JumpScreen(ModalScreen[str | None]):
    """Small modal for entering an existing job or recon id."""

    BINDINGS = [("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    JumpScreen { align: center middle; background: $background 80%; }
    #jump-dialog { width: 64; height: auto; padding: 1 2; border: round $primary; background: $surface; }
    #jump-error { height: auto; color: $error; }
    """

    def __init__(self, project_root: str | Path) -> None:
        super().__init__()
        self.project_root = Path(project_root)

    def compose(self) -> ComposeResult:
        with Vertical(id="jump-dialog"):
            yield Static("Jump to job or recon")
            yield Input(placeholder="Paste job or recon id…", id="jump-id")
            yield Static("", id="jump-error")

    def on_mount(self) -> None:
        self.query_one("#jump-id", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        if re.fullmatch(r"j_[0-9a-fA-F]{12}", value):
            directory = self.project_root / ".snodo" / "jobs" / value
            label = "job"
        elif re.fullmatch(r"rec_[0-9a-fA-F]{6}", value):
            directory = self.project_root / ".snodo" / "recons" / value
            label = "recon"
        else:
            self._show_error("Enter a valid job id (j_…) or recon id (rec_…).")
            return
        if label == "recon" and not (directory / "state.json").is_file():
            self._show_error(f"No {label} {value} in this checkout")
            return
        self.dismiss(value)

    def _show_error(self, message: str) -> None:
        self.query_one("#jump-error", Static).update(message)
        self.query_one("#jump-id", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)
