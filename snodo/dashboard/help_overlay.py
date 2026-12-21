"""Keyboard and terminology help for the terminal dashboard."""

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Static


class HelpScreen(ModalScreen[None]):
    """A compact, dismissible guide to dashboard keys and terminology."""

    BINDINGS = [
        ("escape", "dismiss", "Close help"),
        ("?", "dismiss", "Close help"),
        ("q", "dismiss", "Close help"),
    ]

    DEFAULT_CSS = """
    HelpScreen { align: center middle; background: $background 80%; }
    #help-panel { width: 72; height: auto; max-height: 90%; padding: 1 2; 
        border: round $primary; background: $surface; }
    #help-title { color: $primary; text-style: bold; margin-bottom: 1; }
    #help-keys { height: auto; }
    .help-column { width: 1fr; }
    .help-copy { color: $foreground; }
    .help-note { color: $text-muted; margin-top: 1; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="help-panel"):
            yield Static("Dashboard help", id="help-title")
            with Horizontal(id="help-keys"):
                yield Static(
                    "[bold]1 / 2 / 3 / 4 / 5 / 6 / 7 / 8[/]  Now / Plans / Delivery / Gate / Stats / Config / Protocol / Mail\n"
                    "[bold]w[/]  Cycle Delivery or Stats window (7d / 30d / 90d)\n"
                    "[bold]p[/]  Switch project\n"
                    "[bold]↑ / ↓[/]  Move selection\n"
                    "[bold]Enter[/]  Open task details on a task row\n"
                    "[bold]o[/]  Open in-flight or finished task, recon (Now), or plan intent (Plans)\n"
                    "[bold]s[/]  Paste a job id (j_...) or recon id (rec_...) and press Enter to watch; Esc closes\n"
                    "[bold]/[/]  Filter",
                    classes="help-column help-copy",
                )
                yield Static(
                    "[bold]Space[/]  Freeze the display\n"
                    "[bold]r[/]  Refresh\n"
                    "[bold]t[/]  Change theme\n"
                    "[bold]b[/]  Open web dashboard\n"
                    "[bold]q[/]  Quit",
                    classes="help-column help-copy",
                )
            yield Static(
                "The header chip says whether things are Idle, Running, or Waiting on you.\n"
                "Each segment in the bar stands for one task.\n"
                "Validator lines show the model chosen, who decided, and how likely the choice looked.",
                classes="help-note",
            )
            yield Static("Close with Esc, ? or q", classes="help-note")
