"""Read-only detail for a Gate send-back."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.widgets import Footer, RichLog, Static


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _when(value: Any) -> str:
    if isinstance(value, (int, float)):
        try:
            value = datetime.fromtimestamp(value, timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return "unknown time"
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone().strftime("%Y-%m-%d %H:%M %Z")
        except ValueError:
            return value
    return "unknown time"


def gate_detail(project_root: str | Path, record: dict[str, Any]) -> dict[str, Any]:
    """Build display facts for a Gate row without writing or raising on bad data."""
    root = Path(project_root)
    task_id = str(record.get("task_id") or record.get("task") or "")
    plan = str(record.get("plan") or "unknown plan")
    resolution = str(record.get("resolution") or "pending")
    task_dir = root / ".snodo" / "tasks" / task_id
    state = _read_json(task_dir / "state.json") if task_id else {}
    try:
        paths = list((task_dir / "attempts").glob("*.json"))
    except OSError:
        paths = []
    attempts = []
    for path in paths:
        attempt = _read_json(path)
        halt = attempt.get("halt")
        if not isinstance(halt, dict) or halt.get("status") != "blocked":
            continue
        results = halt.get("validator_results")
        blockers = [item for item in results if isinstance(item, dict) and item.get("severity") == "blocker"] if isinstance(results, list) else []
        attempts.append({
            "time": _when(attempt.get("completed_at")),
            "sort": str(attempt.get("completed_at") or path.stem),
            "validators": [str(item.get("validator_id") or "unknown validator") for item in blockers],
            "messages": [str(item.get("message") or item.get("justification") or item.get("reason") or "Blocker reported without a message") for item in blockers],
            "job_id": attempt.get("job_id") if isinstance(attempt.get("job_id"), str) else None,
            "branch": attempt.get("starting_branch") if isinstance(attempt.get("starting_branch"), str) else None,
        })
    attempts.sort(key=lambda item: item["sort"], reverse=True)
    latest = attempts[0] if attempts else {}
    if resolution == "needs_action":
        validator = latest.get("validators", [record.get("stopping_validator")])[0] or "a validator"
        verdict = f"Needs action: blocked in plan {plan}, last stopped by {validator} {_age(latest.get('sort'))}"
    elif resolution == "landed_after_retry":
        verdict = f"Landed after retry at {latest.get('time', _when(record.get('time')))}"
    elif resolution == "obsolete":
        verdict = f"Obsolete: plan {plan} is archived and the task never landed"
    else:
        verdict = f"Pending: blocked in plan {plan}; task has not landed"
    status = str(state.get("status") or "unknown")
    branch = str(state.get("starting_branch") or latest.get("branch") or "unknown")
    job_id = state.get("job_id") if isinstance(state.get("job_id"), str) else latest.get("job_id")
    commands = ([f"snodo logs {job_id} --watch"] if job_id else [])
    commands.append(f"git show {branch}" if branch != "unknown" else (branch if branch != "unknown" else "Branch: unknown"))
    return {"verdict": verdict, "resolution": resolution, "attempts": attempts, "status": status, "branch": branch, "job_id": job_id, "commands": commands}


def _age(value: Any) -> str:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        seconds = max(0, int((datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return "at the recorded time"
    return f"{seconds // 3600}h ago" if seconds >= 3600 else f"{seconds // 60}m ago"


class GateDetailScreen(ModalScreen[None]):
    """Show the read-only attempt history behind a Gate row."""

    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    GateDetailScreen { layout: vertical; }
    #gate-detail-headline { height: auto; padding: 1; background: $surface; }
    #gate-detail-body { height: 1fr; border: round $primary; }
    #gate-detail-commands { height: auto; padding: 1; }
    """

    def __init__(self, project_root: str | Path, record: dict[str, Any]) -> None:
        super().__init__()
        self.details = gate_detail(project_root, record)

    def compose(self) -> ComposeResult:
        color = {"needs_action": "$warning", "landed_after_retry": "$success", "obsolete": "dim", "pending": "dim"}.get(self.details["resolution"], "dim")
        yield Static(Text(self.details["verdict"], style=color), id="gate-detail-headline")
        yield RichLog(id="gate-detail-body", wrap=True, markup=False)
        yield Static("", id="gate-detail-commands")
        yield Footer()

    def on_mount(self) -> None:
        body = self.query_one("#gate-detail-body", RichLog)
        body.write(f"Current status: {self.details['status']}  ·  Branch: {self.details['branch']}")
        for attempt in self.details["attempts"]:
            body.write(f"\n{attempt['time']} — blocked by {', '.join(attempt['validators']) or 'unknown validator'}")
            for message in attempt["messages"]:
                body.write(f"  {message}")
        if not self.details["attempts"]:
            body.write("No blocked attempts are available.")
        self.query_one("#gate-detail-commands", Static).update("Commands\n" + "\n".join(self.details["commands"]))

    def action_close(self) -> None:
        self.dismiss()
