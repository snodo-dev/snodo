"""Per-user registry of orchestrators and their last-seen timestamps."""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from snodo.infrastructure.state import atomic_update_json
from snodo.paths import resolve_home

_FILENAME = "orchestrators.json"
_RETENTION = timedelta(days=7)
_FIELDS = ("id", "project", "project_name", "name", "registered_at", "last_seen")


def _utc(now: datetime | None) -> datetime:
    value = now if now is not None else datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _seen(record: dict) -> datetime:
    return _utc(datetime.fromisoformat(record["last_seen"].replace("Z", "+00:00")))


def _records(data: dict) -> list[dict]:
    records = data.get("orchestrators", [])
    if not isinstance(records, list):
        raise ValueError("Invalid orchestrator registry")
    return [{key: record[key] for key in _FIELDS} for record in records]


def _read() -> list[dict]:
    try:
        with (resolve_home() / _FILENAME).open(encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return []
    return _records(data)


def _update(now: datetime, callback) -> None:
    def update(data: dict) -> None:
        records = [record for record in _records(data) if now - _seen(record) < _RETENTION]
        callback(records)
        data.clear()
        data["orchestrators"] = records

    atomic_update_json(resolve_home(), _FILENAME, update, strict=True)


def register_orchestrator(project: str | Path, name: str | None = None, now: datetime | None = None) -> dict:
    """Register or refresh an orchestrator identified by project and name."""
    current = _utc(now)
    project_path = Path(project).resolve()
    clean_name = "".join(c for c in (name or "") if unicodedata.category(c) != "Cc").strip()[:60].strip()
    clean_name = clean_name or "orchestrator"
    result: dict = {}

    def register(records: list[dict]) -> None:
        for record in records:
            if record["project"] == str(project_path) and record["name"] == clean_name:
                record["last_seen"] = _timestamp(current)
                result.update(record)
                return
        ids = {record["id"] for record in records}
        identifier = f"orc_{uuid4().hex[:8]}"
        while identifier in ids:
            identifier = f"orc_{uuid4().hex[:8]}"
        result.update(id=identifier, project=str(project_path), project_name=project_path.name,
                      name=clean_name, registered_at=_timestamp(current), last_seen=_timestamp(current))
        records.append(result.copy())

    _update(current, register)
    return result


def touch_orchestrator(orchestrator_id: str, now: datetime | None = None) -> dict | None:
    """Refresh and return a known orchestrator, or return None."""
    current = _utc(now)
    result: dict = {}

    def touch(records: list[dict]) -> None:
        for record in records:
            if record["id"] == orchestrator_id:
                record["last_seen"] = _timestamp(current)
                result.update(record)
                break

    _update(current, touch)
    return result or None


def get_orchestrator(orchestrator_id: str) -> dict | None:
    """Return a record without modifying the registry."""
    return next((record for record in _read() if record["id"] == orchestrator_id), None)


def list_orchestrators(now: datetime | None = None) -> list[dict]:
    """Return non-expired records, ordered by most recently seen."""
    current = _utc(now)
    records = [record for record in _read() if current - _seen(record) < _RETENTION]
    records.sort(key=_seen, reverse=True)
    return [{**record, "seconds_since_seen": int((current - _seen(record)).total_seconds())}
            for record in records]
