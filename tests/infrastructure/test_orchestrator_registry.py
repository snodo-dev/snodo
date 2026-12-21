import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from snodo.infrastructure.orchestrator_registry import (
    get_orchestrator,
    list_orchestrators,
    register_orchestrator,
    touch_orchestrator,
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def test_register_touch_and_list(home, tmp_path):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = register_orchestrator(tmp_path / "project", " Alice ", now=now)
    assert re.fullmatch(r"orc_[0-9a-f]{8}", first["id"])
    assert first["project"] == str((tmp_path / "project").resolve())
    assert first["project_name"] == "project"
    assert first["name"] == "Alice"
    assert first["registered_at"] == "2026-01-01T00:00:00Z"
    again = register_orchestrator(tmp_path / "project", "Alice", now=now + timedelta(seconds=1))
    assert again["id"] == first["id"]
    assert again["registered_at"] == first["registered_at"]
    second = register_orchestrator(tmp_path / "project", "Bob", now=now + timedelta(seconds=2))
    assert second["id"] != first["id"]
    touched = touch_orchestrator(first["id"], now=now + timedelta(seconds=3))
    assert touched["last_seen"] == "2026-01-01T00:00:03Z"
    assert get_orchestrator(first["id"]) == touched
    assert touch_orchestrator("unknown", now=now) is None
    assert get_orchestrator("unknown") is None
    entries = list_orchestrators(now=now + timedelta(seconds=10))
    assert [entry["id"] for entry in entries] == [first["id"], second["id"]]
    assert [entry["seconds_since_seen"] for entry in entries] == [7, 8]


def test_expiration_and_sanitization(home, tmp_path):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    old = register_orchestrator(tmp_path, "old", now=now)
    later = now + timedelta(days=7)
    assert list_orchestrators(now=later) == []
    assert get_orchestrator(old["id"]) == old
    new = register_orchestrator(tmp_path, "\x00" + "a" * 70 + "\n", now=later)
    assert new["name"] == "a" * 60
    data = json.loads((home / "orchestrators.json").read_text())
    assert data == {"orchestrators": [new]}
    assert register_orchestrator(tmp_path, "\x00 \n", now=later)["name"] == "orchestrator"


def test_concurrent_registrations(home, tmp_path):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(lambda name: register_orchestrator(tmp_path, name, now=now), ["a", "b"]))
    assert {record["id"] for record in list_orchestrators(now=now)} == {record["id"] for record in records}
