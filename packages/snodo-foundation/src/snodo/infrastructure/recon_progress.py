"""Read per-agent progress for a recon from its state and event log."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, TypedDict

_logger = logging.getLogger(__name__)


class ReconAgentProgress(TypedDict):
    """The bounded progress facts for one recon agent."""

    lane: int
    model: str | None
    turns: int
    last_event: str | None
    last_tool: str | None
    last_activity_at: str | None


def _confined_file(root: Path, name: str) -> Path | None:
    """Return a regular file inside *root*, refusing links that leave it."""
    try:
        resolved = (root / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    return resolved


def _read_state(root: Path) -> dict[str, Any] | None:
    path = _confined_file(root, "state.json")
    if path is None:
        return None
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, UnicodeDecodeError, RecursionError) as exc:
        _logger.debug("Could not read recon state %s: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def _first_model(agent: Any) -> str | None:
    if isinstance(agent, str):
        return agent or None
    if isinstance(agent, list):
        for model in agent:
            if isinstance(model, str) and model:
                return model
    return None


def _empty_entry(lane: int, model: str | None) -> ReconAgentProgress:
    return {
        "lane": lane,
        "model": model,
        "turns": 0,
        "last_event": None,
        "last_tool": None,
        "last_activity_at": None,
    }


def _last_tool_name(detail: Any) -> str | None:
    if not isinstance(detail, dict):
        return None
    tools = detail.get("tools")
    if not isinstance(tools, list):
        return None
    for tool in reversed(tools):
        if isinstance(tool, dict):
            name = tool.get("name")
            if isinstance(name, str) and name:
                return name
    return None


def _parse_event(raw: bytes) -> dict[str, Any] | None:
    try:
        event = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    if not isinstance(event, dict):
        return None
    lane = event.get("lane")
    kind = event.get("kind")
    model = event.get("model")
    timestamp = event.get("timestamp")
    if isinstance(lane, bool) or not isinstance(lane, int):
        return None
    if not isinstance(kind, str) or not kind:
        return None
    if not isinstance(model, str):
        return None
    if not isinstance(timestamp, str):
        return None
    return {
        "lane": lane,
        "kind": kind,
        "model": model,
        "timestamp": timestamp,
        "detail": event.get("detail"),
    }


def _read_events(root: Path) -> list[dict[str, Any]]:
    path = _confined_file(root, "events.jsonl")
    if path is None:
        return []
    events: list[dict[str, Any]] = []
    try:
        with path.open("rb") as stream:
            for raw in stream:
                if not raw.endswith(b"\n"):
                    break
                if not raw.strip():
                    continue
                event = _parse_event(raw)
                if event is None:
                    _logger.debug("Ignoring unreadable recon event line in %s", path)
                    continue
                events.append(event)
    except OSError as exc:
        _logger.debug("Could not read recon events %s: %s", path, exc)
    return events


def read_recon_progress(recon_dir: str | Path) -> list[ReconAgentProgress]:
    """Return bounded per-agent progress for one recon, in lane order.

    Missing or unreadable files and incomplete or malformed event lines are
    skipped. Only lane, model, tool name, event kind and timestamp leave this
    reader; tool arguments, paths, errors and answers are never included.
    """
    try:
        root = Path(recon_dir).resolve(strict=True)
    except (OSError, RuntimeError):
        return []
    if not root.is_dir():
        return []

    entries: dict[int, ReconAgentProgress] = {}
    state = _read_state(root)
    if state is not None:
        agents = state.get("agents")
        if isinstance(agents, list):
            for lane, agent in enumerate(agents):
                entries[lane] = _empty_entry(lane, _first_model(agent))

    for event in _read_events(root):
        lane = event["lane"]
        entry = entries.get(lane)
        if entry is None:
            entry = _empty_entry(lane, None)
            entries[lane] = entry
        kind = event["kind"]
        entry["model"] = event["model"]
        entry["last_event"] = kind
        entry["last_activity_at"] = event["timestamp"]
        if kind == "tool_turn":
            entry["turns"] += 1
            entry["last_tool"] = _last_tool_name(event["detail"])

    return [entries[lane] for lane in sorted(entries)]


recon_progress = read_recon_progress
