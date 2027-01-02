"""Explicit bulk maintenance operations for cloud sync state."""

from pathlib import Path

from snodo.infrastructure.paths import resolve_home
from snodo.infrastructure.state import atomic_update_json

_REFUSAL_FIELDS = (
    "refused_reason", "refused_range", "refused_at", "refused_status_code",
)


def _update_state(state_path: Path | None, update) -> dict[str, object]:
    path = state_path or resolve_home() / "cloud_sync.json"
    changed: list[str] = []

    def mutate(data: dict) -> None:
        for session_id, session in data.items():
            if not isinstance(session, dict):
                continue
            if update(session):
                changed.append(session_id)

    atomic_update_json(path.parent, path.name, mutate, strict=True)
    return {"count": len(changed), "sessions": changed}


def clear_all_refusals(state_path: Path | None = None) -> dict[str, object]:
    """Clear all recorded refusal fields, preserving cursors and other state."""
    def clear(session: dict) -> bool:
        changed = bool(session.get("refused")) or any(
            field in session for field in _REFUSAL_FIELDS
        )
        session["refused"] = False
        for field in _REFUSAL_FIELDS:
            session.pop(field, None)
        return changed

    return _update_state(state_path, clear)


def reset_all_cursors(state_path: Path | None = None) -> dict[str, object]:
    """Reset cursors to before event 0 while preserving refusals and other fields."""
    def reset(session: dict) -> bool:
        cursor = session.get("last_synced_sequence", 0)
        delivered_zero = session.pop("sequence_zero_delivered", False)
        if cursor == 0 and not delivered_zero:
            return False
        session["last_synced_sequence"] = 0
        return True

    return _update_state(state_path, reset)
