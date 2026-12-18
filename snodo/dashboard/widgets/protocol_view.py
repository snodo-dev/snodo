"""Read-only terminal dashboard view for the restricted protocol snapshot."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

_PROTOCOL_FIELDS = (
    "id",
    "name",
    "version",
    "initial_mode",
    "effective_delivery",
    "disagreement_policy",
)
_MODE_FIELDS = ("id", "name", "tools", "concurrency", "validators")
_VALIDATOR_FIELDS = (
    "id",
    "type",
    "phase",
    "scope",
    "severity_cap",
    "tools",
    "check_tool_access",
    "criteria",
    "modes",
)
_EXECUTION_FIELDS = (
    "max_retries",
    "branch_ttl_days",
    "max_recovery_depth",
    "max_total_fix_attempts",
    "branch_prefix",
    "delivery",
    "auto_merge",
    "parallel_runs",
    "non_blocking",
)
_LIST_FIELDS = frozenset({"tools", "validators", "modes"})


def _scalar(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _list_text(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, str):
        return value if value.strip() else "none"
    if isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
        return ", ".join(items) if items else "none"
    return str(value)


def _criteria_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


def _record_lines(
    record: Mapping[str, Any],
    fields: tuple[str, ...],
    *,
    bullet: bool = False,
) -> list[str]:
    first_prefix = "  - " if bullet else "  "
    rest_prefix = "    " if bullet else "  "
    width = max((len(f"{field}:") for field in fields), default=0)
    lines: list[str] = []
    for index, field in enumerate(fields):
        prefix = first_prefix if index == 0 else rest_prefix
        label = f"{field}:"
        if field == "criteria":
            criteria = _criteria_values(record.get(field))
            if criteria:
                lines.append(f"{prefix}{label}")
                lines.extend(f"{rest_prefix}  - {item}" for item in criteria)
            else:
                lines.append(f"{prefix}{label:<{width}} none")
            continue
        value = (
            _list_text(record.get(field))
            if field in _LIST_FIELDS
            else _scalar(record.get(field))
        )
        lines.append(f"{prefix}{label:<{width}} {value}")
    return lines


def _list_section(
    data: Mapping[str, Any],
    key: str,
    fields: tuple[str, ...],
) -> list[str]:
    items = data.get(key)
    if not isinstance(items, (list, tuple)) or not items:
        return ["  none"]
    lines: list[str] = []
    for item in items:
        record = item if isinstance(item, Mapping) else {}
        if lines:
            lines.append("")
        lines.extend(_record_lines(record, fields, bullet=True))
    return lines


def render_protocol_view(data: Mapping[str, Any]) -> Text:
    """Return literal, readable text for one restricted protocol snapshot."""
    if not isinstance(data, Mapping):
        return Text("Protocol unavailable.")
    if "error" in data:
        message = data.get("error")
        return Text(str(message) if message else "Protocol unavailable.")

    protocol = data.get("protocol")
    protocol = protocol if isinstance(protocol, Mapping) else {}
    execution = data.get("execution")
    execution = execution if isinstance(execution, Mapping) else {}

    sections = (
        ("Protocol", _record_lines(protocol, _PROTOCOL_FIELDS)),
        ("Modes", _list_section(data, "modes", _MODE_FIELDS)),
        ("Validators", _list_section(data, "validators", _VALIDATOR_FIELDS)),
        ("Execution", _record_lines(execution, _EXECUTION_FIELDS)),
    )

    result = Text()
    for heading, lines in sections:
        if result.plain:
            result.append("\n\n")
        result.append(heading, style="bold")
        for line in lines:
            result.append(f"\n{line}")
    return result


class ProtocolView(VerticalScroll):
    """Read-only scrollable view of the restricted protocol snapshot."""

    DEFAULT_CSS = "ProtocolView { height: 1fr; } ProtocolView Static { width: 1fr; }"

    def __init__(self, data: Mapping[str, Any] | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._data = data

    def compose(self) -> ComposeResult:
        yield Static("", id="protocol-text", markup=False)

    def on_mount(self) -> None:
        if self._data is not None:
            self.query_one("#protocol-text", Static).update(
                render_protocol_view(self._data)
            )

    def update_data(self, data: Mapping[str, Any]) -> None:
        """Replace the displayed text from one restricted protocol snapshot."""
        self._data = data
        if self.is_mounted:
            self.query_one("#protocol-text", Static).update(
                render_protocol_view(data)
            )

    def update(self, data: Any) -> None:  # type: ignore[override]
        """Render a snapshot dictionary, or show a transient caller message."""
        if isinstance(data, Mapping):
            self.update_data(data)
        elif self.is_mounted:
            self.query_one("#protocol-text", Static).update(Text(str(data)))
