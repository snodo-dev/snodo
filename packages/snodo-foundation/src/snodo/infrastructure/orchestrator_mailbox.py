"""Persistent, per-project messages for orchestrators sharing a snodo home."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from snodo.infrastructure.state import atomic_update_json
from snodo.paths import resolve_home


class MailboxError(ValueError):
    """A message cannot be accepted by a mailbox."""


def _location(project: str | Path) -> tuple[str, Path, str]:
    path = str(Path(project).resolve())
    directory = resolve_home() / "mailbox"
    name = hashlib.sha256(path.encode("utf-8")).hexdigest()[:16] + ".json"
    return path, directory, name


def _timestamp(now: datetime | None) -> str:
    value = now if now is not None else datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _prepare(directory: Path) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)


def _check_project(data: dict[str, Any], project: str) -> None:
    if "project" in data and data["project"] != project:
        raise ValueError("Mailbox project does not match")


def _load(project: str, directory: Path, name: str) -> dict[str, Any]:
    try:
        with (directory / name).open(encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    _check_project(data, project)
    return data


def send_message(
    to_project: str | Path,
    text: str,
    sender: dict[str, Any] | None = None,
    in_reply_to: str | None = None,
    context_id: str | None = None,
    now: datetime | None = None,
    plan: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Store a message, evicting the oldest read messages when necessary."""
    text = text.strip()
    if not text:
        raise MailboxError("Message text is empty")
    if len(text) > 16384:
        raise MailboxError("Message text is too long")
    if plan is not None:
        if not isinstance(plan, dict):
            raise MailboxError("plan must be a plan reference")
        for key in ("plan", "task"):
            value = plan.get(key)
            if key == "task" and value is None:
                continue
            if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9._-]{1,120}", value) is None:
                raise MailboxError(f"{key} must be 1-120 letters, digits, dots, dashes or underscores")
    project, directory, name = _location(to_project)
    message = {
        "messageId": "msg_" + secrets.token_hex(6),
        "contextId": context_id or "ctx_" + secrets.token_hex(6),
        "role": "ROLE_AGENT",
        "parts": [{"text": text}],
        "metadata": {
            "from": sender or None,
            "toProject": project,
            "sentAt": _timestamp(now),
            "readAt": None,
            "inReplyTo": in_reply_to or None,
        },
    }
    if plan is not None:
        message["metadata"]["plan"] = {"plan": plan["plan"], "task": plan.get("task")}
    _prepare(directory)

    def update(data: dict[str, Any]) -> None:
        _check_project(data, project)
        messages = data.setdefault("messages", [])
        while len(messages) >= 200:
            index = next(
                (i for i, item in enumerate(messages) if item["metadata"]["readAt"]),
                None,
            )
            if index is None:
                raise MailboxError("Mailbox is full")
            messages.pop(index)
        messages.append(message)
        data["project"] = project

    atomic_update_json(directory, name, update, strict=True)
    return message


def read_messages(
    project: str | Path,
    include_read: bool = False,
    limit: int = 50,
    mark_read: bool = True,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return up to limit messages in arrival order, optionally marking them read."""
    path, directory, name = _location(project)
    if limit <= 0:
        return []
    selected: list[dict[str, Any]] = []

    def select(data: dict[str, Any]) -> None:
        _check_project(data, path)
        selected.extend(
            item
            for item in data.get("messages", [])
            if include_read or item["metadata"]["readAt"] is None
        )
        del selected[limit:]
        if mark_read:
            timestamp = _timestamp(now)
            for item in selected:
                if item["metadata"]["readAt"] is None:
                    item["metadata"]["readAt"] = timestamp

    if mark_read:
        _prepare(directory)

        def update(data: dict[str, Any]) -> None:
            select(data)
            data.setdefault("project", path)
            data.setdefault("messages", [])

        atomic_update_json(directory, name, update, strict=True)
    else:
        select(_load(path, directory, name))
    return selected


def get_message(project: str | Path, message_id: str) -> dict[str, Any] | None:
    """Look up a message without changing its read status."""
    path, directory, name = _location(project)
    data = _load(path, directory, name)
    return next(
        (item for item in data.get("messages", []) if item["messageId"] == message_id),
        None,
    )
