"""Small local memory for the getting-started flow.

The only local state the flow keeps is ``start.json`` in the snodo home. It
holds the chosen project, the starter it came from, the remembered trust
answer and protocol fingerprint of a project that brings its own house rules,
when the configured models last answered together with a fingerprint of
the config they were checked with, and whether the optional snodo cloud offer
was declined. An older file may still have a job field; it is ignored and
dropped on the next write. It never holds a key, token, name, email or
protocol text.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from snodo.paths import resolve_home

__all__ = [
    "START_FILE",
    "StartMemory",
    "config_fingerprint",
    "load_start",
    "protocol_fingerprint",
    "save_start",
    "start_path",
]

START_FILE = "start.json"


@dataclass(frozen=True)
class StartMemory:
    """The facts remembered for the getting-started flow."""

    project: str | None = None
    starter: str | None = None
    models_checked_at: float | str | None = None
    models_fingerprint: str | None = None
    trusted_project: str | None = None
    trusted_fingerprint: str | None = None
    cloud_offer_declined: bool = False


def _home(home: str | Path | None = None) -> Path:
    return resolve_home() if home is None else Path(home).expanduser()


def start_path(home: str | Path | None = None) -> Path:
    """Return the path of ``start.json`` in the snodo home."""
    return _home(home) / START_FILE


def _text_or_none(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    return None


def _bool_or_false(value: Any) -> bool:
    return value is True


def _time_or_none(value: Any) -> float | str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        return value
    return None


def _memory_from_data(data: Any) -> StartMemory:
    if not isinstance(data, dict):
        return StartMemory()
    return StartMemory(
        project=_text_or_none(data.get("project", data.get("project_path"))),
        starter=_text_or_none(data.get("starter", data.get("starter_id"))),
        models_checked_at=_time_or_none(data.get("models_checked_at")),
        models_fingerprint=_text_or_none(
            data.get(
                "models_fingerprint",
                data.get(
                    "models_config_fingerprint",
                    data.get("config_fingerprint"),
                ),
            )
        ),
        trusted_project=_text_or_none(data.get("trusted_project")),
        trusted_fingerprint=_text_or_none(
            data.get(
                "trusted_fingerprint",
                data.get(
                    "trusted_protocol_fingerprint",
                    data.get("protocol_fingerprint"),
                ),
            )
        ),
        cloud_offer_declined=_bool_or_false(data.get("cloud_offer_declined")),
    )


def load_start(home: str | Path | None = None) -> StartMemory:
    """Read ``start.json``; a missing or broken file reads as empty."""
    path = start_path(home)
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return StartMemory()
    return _memory_from_data(data)


def save_start(memory: StartMemory, home: str | Path | None = None) -> None:
    """Atomically write ``start.json`` in the snodo home."""
    directory = _home(home)
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "project": memory.project,
        "starter": memory.starter,
        "models_checked_at": memory.models_checked_at,
        "models_fingerprint": memory.models_fingerprint,
        "trusted_project": memory.trusted_project,
        "trusted_fingerprint": memory.trusted_fingerprint,
        "cloud_offer_declined": memory.cloud_offer_declined,
    }
    fd, temporary = tempfile.mkstemp(prefix=".start.json.", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), stat.S_IRUSR | stat.S_IWUSR)
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / START_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def config_fingerprint(home: str | Path | None = None) -> str:
    """Return a secret-free fingerprint of the config file as it is now.

    The raw bytes are hashed and never stored or returned. A missing config
    file hashes as empty bytes, so creating one changes the fingerprint.
    """
    path = _home(home) / "config.yml"
    try:
        data = path.read_bytes()
    except OSError:
        data = b""
    return hashlib.sha256(data).hexdigest()


def protocol_fingerprint(project: str | Path) -> str:
    """Return a secret-free fingerprint of the project's protocol file as it is now.

    The raw bytes are hashed and never stored or returned. A missing protocol
    file hashes as empty bytes.
    """

    path = Path(project).expanduser() / ".snodo" / "protocol.yml"
    try:
        data = path.read_bytes()
    except OSError:
        data = b""
    return hashlib.sha256(data).hexdigest()
