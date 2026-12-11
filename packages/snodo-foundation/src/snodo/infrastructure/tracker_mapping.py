"""Per-checkout mappings between Snodo items and tracker issues."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock

from snodo.infrastructure.atomic_json import atomic_write_json

_logger = logging.getLogger(__name__)


class TrackerMappingStore:
    """Persist tracker references in ``.snodo/trackers.json``.

    ``tracker_identity`` identifies the remote site/project. Entries are scoped
    by both tracker name and identity so changing a configured project cannot
    accidentally reuse its old issue keys.
    """

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root)
        self._directory = self.project_root / ".snodo"
        self._path = self._directory / "trackers.json"
        self._lock_path = self._directory / "trackers.json.lock"

    def get_entry(
        self, tracker: str, tracker_identity: str, plan: str, kind: str, item_id: str
    ) -> dict[str, Any] | None:
        with FileLock(str(self._lock_path)):
            return self._read().get(tracker, {}).get(tracker_identity, {}).get(
                plan, {}
            ).get(_item_key(kind, item_id))

    def put_entry(
        self,
        tracker: str,
        tracker_identity: str,
        plan: str,
        kind: str,
        item_id: str,
        key: str,
        url: str,
        status: str,
    ) -> dict[str, Any]:
        """Create or replace one item mapping and return its stored value."""
        entry = {
            "key": key,
            "url": url,
            "status": status,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        with FileLock(str(self._lock_path)):
            data = self._read()
            data.setdefault(tracker, {}).setdefault(tracker_identity, {}).setdefault(
                plan, {}
            )[_item_key(kind, item_id)] = entry
            self._write(data)
        return entry

    def list_plan_entries(
        self, tracker: str, tracker_identity: str, plan: str
    ) -> dict[str, dict[str, Any]]:
        with FileLock(str(self._lock_path)):
            entries = self._read().get(tracker, {}).get(tracker_identity, {}).get(plan, {})
            return dict(entries)

    def drop_plan_entries(self, tracker: str, tracker_identity: str, plan: str) -> None:
        with FileLock(str(self._lock_path)):
            data = self._read()
            plans = data.get(tracker, {}).get(tracker_identity, {})
            plans.pop(plan, None)
            if not plans:
                data.get(tracker, {}).pop(tracker_identity, None)
            if not data.get(tracker):
                data.pop(tracker, None)
            self._write(data)

    def _read(self) -> dict[str, Any]:
        try:
            value = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return value
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError) as exc:
            _logger.warning("Corrupt trackers.json (%s) — returning empty", exc)
        return {}

    def _write(self, data: dict[str, Any]) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._path, data, trailing_newline=True)


def _item_key(kind: str, item_id: str) -> str:
    return f"{kind}:{item_id}"
