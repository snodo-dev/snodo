"""Contract tests for the pure cloud plan-detail payload builder."""

import copy
import json

from snodo.infrastructure.plan_detail_payload import (
    MAX_PAYLOAD_BYTES,
    PLAN_DETAIL_VERSION,
    build_plan_detail_payload,
    plan_detail_digest,
)


def small_detail():
    return {
        "usage": {},
        "validator_models": {},
        "validator_selection": {},
        "now": {"running": {"1.1_a": ["line"]}, "owned": {"1.1_a": ["a.py"]}},
        "run_window": {"start": 1, "end": 2},
        "events": [{"t": 1, "type": "plan_run"}],
        "siblings": {"intent_known": False, "siblings": []},
        "name": "example",
        "intent": "Build it",
        "intent_ref": "intent-123",
        "intent_text": "Build it",
        "integration": {"branch": "plan/x", "base_branch": "main", "base_sha": "abc"},
        "delivery": {"status": "open"},
        "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_a"]}],
        "tasks": {"1.1_a": {"status": "pending", "wave": 1, "runs": []}},
        "validators": {},
    }


def test_envelope_keys_for_small_detail_without_truncated():
    payload = build_plan_detail_payload(small_detail(), "example")
    assert set(payload) == {"detail_version", "plan_name", "intent_ref", "detail"}
    assert payload["detail_version"] == PLAN_DETAIL_VERSION
    assert payload["plan_name"] == "example"
    assert payload["intent_ref"] == "intent-123"
    assert "truncated" not in payload


def test_now_is_removed_and_input_is_not_mutated():
    detail = small_detail()
    original = copy.deepcopy(detail)
    payload = build_plan_detail_payload(detail, "example")
    assert "now" not in payload["detail"]
    assert detail == original
    assert "now" in detail


def test_intent_ref_is_null_when_missing_or_empty():
    detail = small_detail()
    detail.pop("intent_ref")
    assert build_plan_detail_payload(detail, "example")["intent_ref"] is None
    detail["intent_ref"] = ""
    assert build_plan_detail_payload(detail, "example")["intent_ref"] is None
    detail["intent_ref"] = 7
    assert build_plan_detail_payload(detail, "example")["intent_ref"] is None


def test_two_thousand_events_trim_to_newest_five_hundred():
    detail = small_detail()
    events = [{"t": i, "type": "task_event", "task": f"1.{i}", "pad": "x" * 400}
              for i in range(2000)]
    detail["events"] = events
    payload = build_plan_detail_payload(detail, "example")
    assert payload is not None
    assert payload["truncated"] is True
    assert len(payload["detail"]["events"]) == 500
    assert payload["detail"]["events"][0]["t"] == 1500
    assert payload["detail"]["events"][-1]["t"] == 1999


def test_larger_detail_trims_events_to_two_hundred_then_runs_to_three():
    detail = small_detail()
    detail["events"] = [
        {"t": i, "type": "task_event", "task": f"1.{i}", "pad": "e" * 600}
        for i in range(2000)
    ]
    detail["tasks"] = {
        f"1.{index}": {
            "status": "pending",
            "wave": 1,
            "runs": [{"started_at": n, "pad": "r" * 600} for n in range(20)],
        }
        for index in range(20)
    }
    payload = build_plan_detail_payload(detail, "example")
    assert payload is not None
    assert payload["truncated"] is True
    assert len(payload["detail"]["events"]) == 200
    assert payload["detail"]["events"][0]["t"] == 1800
    for task in payload["detail"]["tasks"].values():
        assert [run["started_at"] for run in task["runs"]] == [17, 18, 19]
    assert len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
               .encode("utf-8")) <= MAX_PAYLOAD_BYTES


def test_payload_that_cannot_fit_returns_none():
    detail = small_detail()
    detail["intent_text"] = "x" * (MAX_PAYLOAD_BYTES + 1024)
    assert build_plan_detail_payload(detail, "example") is None


def test_project_root_is_stripped_from_nested_strings():
    detail = small_detail()
    detail["events"] = [
        {"t": 1, "type": "task_event", "task": "1.1_a",
         "path": "/work/project/src/app.py"},
        {"t": 2, "type": "task_event", "task": "1.1_a",
         "note": "touched /work/project"},
    ]
    detail["tasks"]["1.1_a"]["runs"] = [
        {"log": "file /work/project/a.py and /work/project"}
    ]
    payload = build_plan_detail_payload(detail, "example", project_root="/work/project")
    assert payload is not None
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    assert "/work/project" not in encoded
    assert payload["detail"]["events"][0]["path"] == "src/app.py"
    assert payload["detail"]["events"][1]["note"] == "touched "
    assert payload["detail"]["tasks"]["1.1_a"]["runs"][0]["log"] == "file a.py and "


def test_digest_is_stable_and_changes_with_status():
    first = build_plan_detail_payload(small_detail(), "example")
    reordered = small_detail()
    reordered["tasks"]["1.1_a"]["status"] = "completed"
    second = build_plan_detail_payload(reordered, "example")
    assert plan_detail_digest(first) == plan_detail_digest(copy.deepcopy(first))
    assert plan_detail_digest(first) != plan_detail_digest(second)
