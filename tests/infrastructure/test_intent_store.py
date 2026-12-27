import json

import pytest

from snodo.infrastructure.audit import _LOCAL_EVENT_DATA_KEYS
from snodo.infrastructure.intent_store import IntentError, IntentStore


class Audit:
    def __init__(self):
        self.events = []

    def append_event(self, kind, data):
        self.events.append((kind, data))


def test_record_read_list_and_local_audit(tmp_path):
    audit = Audit()
    store = IntentStore(tmp_path, audit)
    one = store.record("First", issue="#1042")
    two = store.record("Correction", supersedes=one["id"])
    assert store.get(one["id"]) == one
    assert [r["id"] for r in store.list()] == [two["id"], one["id"]]
    assert audit.events[-1] == ("intent_recorded", {"intent_id": two["id"], "issue": None, "supersedes": one["id"]})
    assert tuple(audit.events[-1][1]) == _LOCAL_EVENT_DATA_KEYS["intent_recorded"]


def test_validation(tmp_path):
    store = IntentStore(tmp_path, Audit())
    for text in ("", "  "):
        with pytest.raises(IntentError):
            store.record(text)
    with pytest.raises(IntentError, match="exceeds"):
        store.record("x" * 10_001)
    with pytest.raises(IntentError, match="not found"):
        store.record("x", supersedes="int_000000")
    with pytest.raises(IntentError, match="Malformed"):
        store.get("../bad")


def test_atomic_file_is_complete(tmp_path):
    store = IntentStore(tmp_path, Audit())
    record = store.record("durable")
    assert (store.directory / record["id"] / "intent.json").read_text().endswith("\n")
    assert list((store.directory / record["id"]).iterdir()) == [store.directory / record["id"] / "intent.json"]


SOURCE = {
    "service": "github",
    "target": "snodo-dev/snodo",
    "external_id": "I_kwDO123",
    "url": "https://github.com/snodo-dev/snodo/issues/7",
    "fetched_at": "2026-12-27T10:00:00Z",
    "author": "octocat",
    "author_role": "operator",
}


def test_record_with_source_round_trips_and_keeps_audit_shape(tmp_path):
    audit = Audit()
    store = IntentStore(tmp_path, audit)
    record = store.record("From an issue", source=SOURCE)
    assert record["source"] == SOURCE
    assert store.get(record["id"]) == record
    assert store.list() == [record]
    assert audit.events[-1] == ("intent_recorded", {"intent_id": record["id"], "issue": None, "supersedes": None})
    assert tuple(audit.events[-1][1]) == _LOCAL_EVENT_DATA_KEYS["intent_recorded"]


def test_record_without_source_keeps_shape(tmp_path):
    store = IntentStore(tmp_path, Audit())
    record = store.record("Plain")
    assert set(record) == {"id", "text", "created_at", "issue", "supersedes"}
    assert store.get(record["id"]) == record


def test_source_optional_fields_are_optional(tmp_path):
    store = IntentStore(tmp_path, Audit())
    source = {key: SOURCE[key] for key in ("service", "target", "external_id", "url", "fetched_at")}
    record = store.record("Minimal source", source=source)
    assert record["source"] == source
    assert store.get(record["id"])["source"] == source
    record = store.record("Null author", source={**source, "author": None, "author_role": None})
    assert store.get(record["id"])["source"]["author"] is None


def test_source_validation_rejects_bad_shapes(tmp_path):
    store = IntentStore(tmp_path, Audit())
    missing = dict(SOURCE)
    del missing["external_id"]
    cases = [
        "not a dict",
        {},
        missing,
        {**SOURCE, "unexpected": "value"},
        {**SOURCE, "service": ""},
        {**SOURCE, "url": "   "},
        {**SOURCE, "target": 42},
        {**SOURCE, "fetched_at": "not-a-date"},
        {**SOURCE, "fetched_at": 123},
        {**SOURCE, "author": 7},
        {**SOURCE, "author_role": []},
        {**SOURCE, "service": "x" * 2_001},
    ]
    for source in cases:
        with pytest.raises(IntentError):
            store.record("bad source", source=source)


def test_get_rejects_malformed_source(tmp_path):
    store = IntentStore(tmp_path, Audit())
    record = store.record("With source", source=SOURCE)
    path = store.directory / record["id"] / "intent.json"
    data = json.loads(path.read_text())
    data["source"]["extra"] = "nope"
    path.write_text(json.dumps(data))
    with pytest.raises(IntentError):
        store.get(record["id"])


def test_find_by_source_returns_newest_match_or_none(tmp_path):
    store = IntentStore(tmp_path, Audit())
    first = store.record("First", source=SOURCE)
    second = store.record("Second", source=SOURCE)
    other = store.record("Other", source={**SOURCE, "target": "snodo-dev/other"})
    plain = store.record("Plain")
    assert store.find_by_source("github", "snodo-dev/snodo", "I_kwDO123") == second
    assert store.find_by_source("github", "snodo-dev/snodo", "missing") is None
    assert store.find_by_source("github", "snodo-dev/other", "I_kwDO123") == other
    assert store.find_by_source("github", "snodo-dev/snodo", "I_kwDO123")["id"] != first["id"]
    assert store.get(plain["id"]) == plain
