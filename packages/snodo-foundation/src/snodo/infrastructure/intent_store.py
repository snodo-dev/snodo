"""Immutable local intent records (ADR 026/027/038)."""
from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from snodo.infrastructure.atomic_json import atomic_write_json


class IntentError(ValueError):
    """Invalid intent operation or record."""


_ID_RE = re.compile(r"^int_[0-9a-f]{6}$")
_MESSAGE_ID_RE = re.compile(r"^msg_[0-9a-f]{12}$")
MAX_INTENT_TEXT_LENGTH = 10_000
MAX_INTENT_SOURCE_VALUE_LENGTH = 2_000
_SOURCE_REQUIRED_KEYS = ("service", "target", "external_id", "url", "fetched_at")
_SOURCE_OPTIONAL_KEYS = ("author", "author_role")
_SOURCE_KEYS = frozenset(_SOURCE_REQUIRED_KEYS + _SOURCE_OPTIONAL_KEYS)


def _validate_source(source) -> dict:
    if not isinstance(source, dict):
        raise IntentError("Intent source must be an object")
    unknown = sorted(str(key) for key in set(source) - _SOURCE_KEYS)
    if unknown:
        raise IntentError(f"Unknown intent source keys: {', '.join(unknown)}")
    missing = [key for key in _SOURCE_REQUIRED_KEYS if key not in source]
    if missing:
        raise IntentError(f"Missing intent source keys: {', '.join(missing)}")
    for key in _SOURCE_REQUIRED_KEYS:
        value = source[key]
        if not isinstance(value, str) or not value.strip():
            raise IntentError(f"Intent source {key} must be a non-empty string")
        if len(value) > MAX_INTENT_SOURCE_VALUE_LENGTH:
            raise IntentError(f"Intent source {key} exceeds {MAX_INTENT_SOURCE_VALUE_LENGTH} characters")
    try:
        datetime.fromisoformat(source["fetched_at"])
    except ValueError as exc:
        raise IntentError(f"Intent source fetched_at must be an ISO 8601 timestamp: {source['fetched_at']!r}") from exc
    for key in _SOURCE_OPTIONAL_KEYS:
        if key in source:
            value = source[key]
            if value is not None and not isinstance(value, str):
                raise IntentError(f"Intent source {key} must be a string or null")
            if isinstance(value, str) and len(value) > MAX_INTENT_SOURCE_VALUE_LENGTH:
                raise IntentError(f"Intent source {key} exceeds {MAX_INTENT_SOURCE_VALUE_LENGTH} characters")
    return dict(source)


class IntentStore:
    """Store immutable intent records in a project's .snodo directory."""

    def __init__(self, project_root: str | Path, audit_log=None):
        self.project_root = Path(project_root).resolve()
        self.directory = self.project_root / ".snodo" / "intents"
        self._audit_log = audit_log

    def record(self, text: str, issue: str | None = None, supersedes: str | None = None,
               from_message: dict | None = None, source: dict | None = None) -> dict:
        if not isinstance(text, str) or not text.strip():
            raise IntentError("Intent text must be non-empty")
        if len(text) > MAX_INTENT_TEXT_LENGTH:
            raise IntentError(f"Intent text exceeds {MAX_INTENT_TEXT_LENGTH} characters")
        if from_message is not None:
            message_id = from_message.get("message_id") if isinstance(from_message, dict) else None
            if not isinstance(message_id, str) or not _MESSAGE_ID_RE.fullmatch(message_id):
                raise IntentError(f"Malformed message id: {message_id!r}")
        if supersedes is not None:
            self.get(supersedes)
        validated_source = _validate_source(source) if source is not None else None
        self.directory.mkdir(parents=True, exist_ok=True)
        while True:
            intent_id = f"int_{secrets.token_hex(3)}"
            record_dir = self.directory / intent_id
            try:
                record_dir.mkdir()
                break
            except FileExistsError:
                continue
        record = {"id": intent_id, "text": text, "created_at": datetime.now(UTC).isoformat(),
                  "issue": issue, "supersedes": supersedes}
        if from_message is not None:
            record["from_message"] = from_message
        if validated_source is not None:
            record["source"] = validated_source
        atomic_write_json(record_dir / "intent.json", record, trailing_newline=True)
        if self._audit_log is None:
            from snodo.infrastructure.audit import get_audit_log
            from snodo.project import get_project_id
            project_id, _ = get_project_id(str(self.project_root))
            self._audit_log = get_audit_log(str(self.project_root / ".snodo" / "audit.log"), project_id=project_id)
        self._audit_log.append_event("intent_recorded", {"intent_id": intent_id, "issue": issue, "supersedes": supersedes})
        return record

    def get(self, intent_id: str) -> dict:
        if not isinstance(intent_id, str) or not _ID_RE.fullmatch(intent_id):
            raise IntentError(f"Malformed intent id: {intent_id!r}")
        path = self.directory / intent_id / "intent.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("id") != intent_id or not isinstance(data.get("text"), str):
                raise ValueError("record fields are invalid")
            if "source" in data:
                _validate_source(data["source"])
            return data
        except FileNotFoundError as exc:
            raise IntentError(f"Intent not found: {intent_id}") from exc
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise IntentError(f"Cannot read intent {intent_id}: {exc}") from exc

    def list(self) -> list[dict]:
        if not self.directory.exists():
            return []
        records = [self.get(path.name) for path in self.directory.iterdir() if path.is_dir() and _ID_RE.fullmatch(path.name)]
        return sorted(records, key=lambda item: item["created_at"], reverse=True)

    def find_by_source(self, service: str, target: str, external_id: str) -> dict | None:
        for record in self.list():
            source = record.get("source")
            if (isinstance(source, dict) and source.get("service") == service
                    and source.get("target") == target and source.get("external_id") == external_id):
                return record
        return None
