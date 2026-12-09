"""The compact, snapshot-driven Now dashboard view."""

from typing import Any

from textual.app import ComposeResult
from textual.containers import Grid, Vertical
from textual.message import Message

from snodo.dashboard.widgets.flight import FlightTree
from snodo.dashboard.widgets.outcomes import OutcomesTable, WaitingStrip
from snodo.dashboard.widgets.recons import ReconsTable
from snodo.dashboard.widgets.tile import MetricTile


class NowView(Vertical):
    """A calm overview of current work and recent outcomes."""

    DEFAULT_CSS = """
    NowView { height: 1fr; }
    #now-tiles { height: auto; grid-size: 4 1; grid-columns: 1fr 1fr 1fr 1fr; }
    #now-flight { height: 1fr; min-height: 5; }
    #now-recons { height: auto; max-height: 8; }
    #now-waiting { height: auto; }
    #now-outcomes { height: 8; min-height: 4; }
    NowView.narrow #now-tiles { grid-size: 2 2; grid-columns: 1fr 1fr; }
    """

    class TaskSelected(Message):
        """Forward a task activation without opening a detail view."""

        def __init__(self, plan: str, task_id: str, facts: dict[str, Any]) -> None:
            super().__init__()
            self.plan, self.task_id, self.facts = plan, task_id, facts

    def compose(self) -> ComposeResult:
        with Grid(id="now-tiles"):
            yield MetricTile("In flight", id="tile-in-flight")
            yield MetricTile("Landed", id="tile-landed")
            yield MetricTile("First try", id="tile-first-try")
            yield MetricTile("Cost", id="tile-cost")
        yield FlightTree(id="now-flight")
        yield ReconsTable(id="now-recons")
        yield WaitingStrip(id="now-waiting")
        yield OutcomesTable(id="now-outcomes")

    def on_mount(self) -> None:
        self.apply({})
        self._fit_tiles()

    def on_resize(self) -> None:
        self._fit_tiles()

    def _fit_tiles(self) -> None:
        self.set_class(self.size.width < 80, "narrow")

    def apply(self, snapshot: dict[str, Any]) -> None:
        """Apply one snapshot to existing widgets; missing sections stay quiet."""
        tiles = snapshot.get("tiles")
        tile_values = tiles if isinstance(tiles, dict) else {}
        for key, widget_id in (
            ("in_flight", "tile-in-flight"), ("landed", "tile-landed"),
            ("first_try", "tile-first-try"), ("cost", "tile-cost"),
        ):
            value = tile_values.get(key)
            self.query_one(f"#{widget_id}", MetricTile).update(
                value if isinstance(value, dict) else {"value": None, "note": None},
                tile_values.get("hourly") if key == "landed" else None,
            )
        for section, widget_id, cls in (
            ("in_flight", "now-flight", FlightTree),
            ("recons", "now-recons", ReconsTable),
            ("waiting", "now-waiting", WaitingStrip),
            ("outcomes", "now-outcomes", OutcomesTable),
        ):
            value = snapshot.get(section)
            self.query_one(f"#{widget_id}", cls).update(value if isinstance(value, list) else [])

    def set_filter(self, text: str) -> None:
        """Pass the same text filter to in-flight and outcome rows."""
        self.query_one("#now-flight", FlightTree).filter(text)
        self.query_one("#now-outcomes", OutcomesTable).filter(text)
        self.query_one("#now-recons", ReconsTable).filter(text)

    def on_flight_tree_task_selected(self, message: FlightTree.TaskSelected) -> None:
        self.post_message(self.TaskSelected(message.plan, message.task_id, message.facts))
