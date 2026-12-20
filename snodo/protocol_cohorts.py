"""Group task items into cohorts around saved protocol changes.

A saved protocol change leaves a sibling backup named
``protocol.yml.bak-<UTC stamp>``; the timestamp in that name marks the
boundary between the protocol revision in effect before it and the one after.
This module is pure: it takes backup names and item records and returns plain
data. Reading the filesystem stays with ``snodo.protocol_store`` and the
caller decides which items to pass. Manual protocol edits that leave no backup
are intentionally not boundaries.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
import re
from typing import Any

from snodo.protocol_store import BACKUP_PREFIX


_BACKUP_STAMP_RE = re.compile(
    rf"{re.escape(BACKUP_PREFIX)}(\d{{8}}T\d{{6}}Z)(?:-\d+)?"
)
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"


def parse_backup_instant(name: Any) -> datetime | None:
    """Return the UTC instant encoded in a backup name, or ``None``.

    The backup naming scheme is second-resolution UTC with an optional numeric
    collision suffix (``-1``, ``-2``, ...). The suffix is ignored, so backups
    from the same second share one instant. Names that do not match the scheme
    or carry an invalid calendar date/time do not parse.
    """
    if not isinstance(name, str):
        return None
    match = _BACKUP_STAMP_RE.fullmatch(name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), _STAMP_FORMAT).replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None


def _parse_time(value: Any) -> datetime | None:
    """Normalize an item timestamp to UTC, returning ``None`` when invalid."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _backup_name(entry: Any) -> Any:
    """Accept a plain backup name or a ``list_protocol_backups`` row."""
    if isinstance(entry, Mapping):
        return entry.get("name")
    return entry


def _item_value(item: Any, key: str) -> Any:
    if isinstance(item, Mapping):
        return item.get(key)
    return getattr(item, key, None)


def _item_id(item: Any) -> Any:
    value = _item_value(item, "id")
    if value is None:
        value = _item_value(item, "task_id")
    return value


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def build_protocol_cohorts(
    backups: Iterable[Any], items: Iterable[Any]
) -> dict[str, Any]:
    """Build before/after protocol windows and assign items to them.

    ``backups`` is an iterable of backup names (or rows with a ``name``).
    ``items`` is an iterable of mappings, or objects, carrying ``id`` (or
    ``task_id``) and optional ``started_at`` and ``completed_at`` values.

    Boundaries are sorted distinct backup instants. Each window is half-open:
    it includes its start and excludes its end, so an item whose completion
    falls exactly on a boundary belongs to the later window. The first window
    has no start, the last has no end, and no backups yields one window with
    neither bound.

    An item with no valid completion time is listed in ``unassigned_ids``. An
    item whose valid start falls in an earlier window than its completion is
    listed in ``spanning_ids`` and kept out of every window's cohort.
    ``ignored_backup_count`` counts backup names that did not parse.
    """
    boundaries: list[datetime] = []
    ignored = 0
    for entry in backups:
        instant = parse_backup_instant(_backup_name(entry))
        if instant is None:
            ignored += 1
        else:
            boundaries.append(instant)
    boundaries = sorted(set(boundaries))

    windows: list[dict[str, Any]] = [
        {
            "start": _iso(boundaries[index - 1] if index > 0 else None),
            "end": _iso(boundaries[index] if index < len(boundaries) else None),
            "item_ids": [],
        }
        for index in range(len(boundaries) + 1)
    ]

    unassigned_ids: list[Any] = []
    spanning_ids: list[Any] = []
    for item in items:
        item_id = _item_id(item)
        completed = _parse_time(_item_value(item, "completed_at"))
        if completed is None:
            unassigned_ids.append(item_id)
            continue
        end_index = bisect_right(boundaries, completed)
        started = _parse_time(_item_value(item, "started_at"))
        if started is not None and bisect_right(boundaries, started) < end_index:
            spanning_ids.append(item_id)
            continue
        windows[end_index]["item_ids"].append(item_id)

    return {
        "windows": windows,
        "unassigned_ids": unassigned_ids,
        "unassigned_count": len(unassigned_ids),
        "spanning_ids": spanning_ids,
        "spanning_count": len(spanning_ids),
        "ignored_backup_count": ignored,
    }


def protocol_cohorts(backups: Iterable[Any], items: Iterable[Any]) -> dict[str, Any]:
    """Alias for :func:`build_protocol_cohorts`."""
    return build_protocol_cohorts(backups, items)
