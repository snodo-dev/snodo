import json

from snodo.infrastructure.cloud_sync_reset import (
    clear_all_refusals,
    reset_all_cursors,
)


def test_clear_all_refusals_preserves_cursors_and_other_fields(tmp_path):
    path = tmp_path / "cloud_sync.json"
    original = {
        "session-a": {"refused": True, "refused_reason": "no", "last_synced_sequence": 8, "pending_count": 2},
        "project:one": {"refused": True, "refused_status_code": 403, "last_synced_sequence": 4},
        "session-b": {"refused": False, "last_synced_sequence": 0},
    }
    path.write_text(json.dumps(original))

    result = clear_all_refusals(path)

    saved = json.loads(path.read_text())
    assert result == {"count": 2, "sessions": ["session-a", "project:one"]}
    assert saved["session-a"] == {"refused": False, "last_synced_sequence": 8, "pending_count": 2}
    assert saved["project:one"] == {"refused": False, "last_synced_sequence": 4}
    assert saved["session-b"] == original["session-b"]


def test_reset_all_cursors_preserves_refusals_and_other_fields(tmp_path):
    path = tmp_path / "cloud_sync.json"
    original = {
        "session-a": {"refused": True, "refused_reason": "no", "last_synced_sequence": 8},
        "project:one": {"refused": False, "last_synced_sequence": 4},
        "session-b": {"last_synced_sequence": 0, "pending_count": 1},
    }
    path.write_text(json.dumps(original))

    result = reset_all_cursors(path)

    saved = json.loads(path.read_text())
    assert result == {"count": 2, "sessions": ["session-a", "project:one"]}
    assert saved["session-a"] == {"refused": True, "refused_reason": "no", "last_synced_sequence": 0}
    assert saved["project:one"] == {"refused": False, "last_synced_sequence": 0}
    assert saved["session-b"] == original["session-b"]


def test_operations_are_safe_for_missing_and_empty_files(tmp_path):
    path = tmp_path / "cloud_sync.json"
    assert clear_all_refusals(path) == {"count": 0, "sessions": []}
    assert reset_all_cursors(path) == {"count": 0, "sessions": []}
    path.write_text("")
    assert clear_all_refusals(path) == {"count": 0, "sessions": []}
    assert reset_all_cursors(path) == {"count": 0, "sessions": []}
