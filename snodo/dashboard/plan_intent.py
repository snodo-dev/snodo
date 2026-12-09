"""Plan intent modal for the terminal dashboard."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.containers import ScrollableContainer
from textual.widgets import Footer, Markdown, Static

from snodo.dashboard.widgets.summary import _relative_age


class PlanIntentScreen(ModalScreen[None]):
    """Show a plan's purpose and high-level progress."""

    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    PlanIntentScreen { layout: vertical; }
    #plan-intent-header { height: auto; max-height: 8; padding: 1; background: $surface; }
    #plan-intent-body { height: 1fr; border: round $primary; padding: 1 2; }
    #plan-intent-markdown { height: auto; }
    #plan-intent-keys { height: 1; padding: 0 1; color: $text-muted; }
    """

    def __init__(self, plan: dict[str, Any]) -> None:
        super().__init__()
        self.plan = plan

    def compose(self) -> ComposeResult:
        plan = self.plan
        tasks = plan.get("tasks")
        if isinstance(tasks, dict):
            total = len(tasks)
            done = sum(status in ("completed", "merged") for status in tasks.values())
        elif tasks is not None:
            total = len(tasks)
            done = sum(task.get("status") in ("completed", "merged") for task in tasks)
        else:
            total = int(plan.get("tasks_total") or 0)
            done = int(plan.get("tasks_completed") or 0)
        delivery = {"in_main": "in main", "not_in_main": "not in main", "no_branch": "no branch"}.get(plan.get("delivery"), "—")
        updated = _relative_age(plan.get("updated_at") or plan.get("last_updated"))
        yield Static(
            f"Plan: {plan.get('name') or '—'}  ·  Status: {done}/{total} done\n"
            f"Delivery: {delivery}  ·  Queue: {plan.get('queue') or '—'}  ·  Last updated: {updated}",
            id="plan-intent-header",
        )
        yield ScrollableContainer(
            Markdown(
                str(plan.get("intent") or "No intent provided."),
                id="plan-intent-markdown",
                open_links=False,
            ),
            id="plan-intent-body",
        )
        yield Static("Esc close  ·  ↑/↓ scroll", id="plan-intent-keys")
        yield Footer()


    def action_close(self) -> None:
        self.dismiss()
