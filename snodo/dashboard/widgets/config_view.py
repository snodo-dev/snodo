"""Read-only terminal dashboard view for the allowlisted config projection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

_MODEL_SELECTION_FIELDS = ("selector", "objective", "applied_to", "scorer")
_CODER_FIELDS = ("max_tool_turns", "timeout_seconds", "silence_timeout_seconds")
_VALIDATOR_FIELDS = ("max_tool_turns",)


def _format_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) if value else "—"
    return str(value)


def _section(heading: str, values: Any, fields: tuple[str, ...]) -> tuple[str, list[tuple[str, str]], str | None]:
    if not isinstance(values, Mapping):
        return heading, [], None
    rows = [(field, _format_value(values[field])) for field in fields if field in values]
    return heading, rows, None


def render_config_view(data: Mapping[str, Any]) -> str:
    """Return a short aligned text block for one allowlisted config projection."""
    if not isinstance(data, Mapping) or not data.get("available"):
        reason = data.get("reason") if isinstance(data, Mapping) else None
        return str(reason) if reason else "Configuration unavailable."

    sections: list[tuple[str, list[tuple[str, str]], str | None]] = []
    selection = data.get("model_selection")
    if isinstance(selection, Mapping) and selection.get("configured"):
        sections.append(_section("Model selection", selection, _MODEL_SELECTION_FIELDS))
    else:
        sections.append(("Model selection", [], "Not configured"))

    llm = data.get("llm")
    if isinstance(llm, Mapping):
        sections.append(_section("Coder", llm.get("coder"), _CODER_FIELDS))
        sections.append(_section("Validator", llm.get("validator"), _VALIDATOR_FIELDS))

    labels = [label for _, rows, _ in sections for label, _ in rows]
    width = max((len(label) for label in labels), default=0)
    blocks: list[str] = []
    for heading, rows, note in sections:
        lines = [heading]
        if note is not None:
            lines.append(f"  {note}")
        for label, value in rows:
            lines.append(f"  {label:<{width}}  {value}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


class ConfigView(VerticalScroll):
    """Read-only aligned text block for the allowlisted config projection."""

    DEFAULT_CSS = "ConfigView { height: 1fr; }"

    def __init__(self, data: Mapping[str, Any] | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._data = data

    def compose(self) -> ComposeResult:
        yield Static("", id="config-text")

    def on_mount(self) -> None:
        if self._data is not None:
            self.query_one("#config-text", Static).update(render_config_view(self._data))

    def update_data(self, data: Mapping[str, Any]) -> None:
        """Replace the displayed text from one allowlisted projection."""
        self._data = data
        if self.is_mounted:
            self.query_one("#config-text", Static).update(render_config_view(data))

    def update(self, data: Any) -> None:  # type: ignore[override]
        """Render a projection dictionary, or show a transient caller message."""
        if isinstance(data, Mapping):
            self.update_data(data)
        elif self.is_mounted:
            self.query_one("#config-text", Static).update(str(data))
