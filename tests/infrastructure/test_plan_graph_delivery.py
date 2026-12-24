"""Tests for plan-graph delivery facts read from the audit log tail."""

import json

from snodo.infrastructure import plan_graph_delivery
from snodo.infrastructure.plan_graph_delivery import delivery_for_task


def _event(event_type, **data):
    return json.dumps({
        "event_type": event_type,
        "timestamp": "2026-12-24T00:00:00+00:00",
        "data": data,
    })


def _write_lines(root, lines):
    directory = root / ".snodo"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "audit.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_events(root, *events):
    _write_lines(root, [_event(event_type, **data) for event_type, data in events])


def test_merge_sha_is_newest_matching_task_merged(tmp_path):
    _write_events(
        tmp_path,
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "plan", "merge_sha": "old"}),
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "plan", "merge_sha": "new"}),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["merge_sha"] == "new"


def test_merge_sha_null_when_no_task_merged(tmp_path):
    _write_events(
        tmp_path,
        ("dispatch", {"task_ref": "1.1_a", "plan_name": "plan", "coder": "c"}),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["merge_sha"] is None


def test_coder_name_and_model_from_newest_dispatch(tmp_path):
    _write_events(
        tmp_path,
        ("dispatch", {
            "task_ref": "1.1_a", "plan_name": "plan",
            "coder": "old-coder", "coder_model": "old-model",
        }),
        ("dispatch", {
            "task_ref": "1.1_a", "plan_name": "plan",
            "coder": "new-coder", "coder_model": "new-model",
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["coder"] == {
        "name": "new-coder",
        "model": "new-model",
    }


def test_coder_fields_null_individually_when_absent(tmp_path):
    _write_events(
        tmp_path,
        ("dispatch", {"task_ref": "1.1_a", "plan_name": "plan", "coder": "only-name"}),
        ("dispatch", {"task_ref": "1.2_b", "plan_name": "plan", "coder_model": "only-model"}),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["coder"] == {
        "name": "only-name",
        "model": None,
    }
    assert delivery_for_task(tmp_path, "plan", "1.2_b")["coder"] == {
        "name": None,
        "model": "only-model",
    }


def test_outcomes_newest_validate_prefers_post_execute_phase(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "post_execute",
            "results": [
                {"validator_id": "security", "severity": "pass"},
                {"validator_id": "quality", "severity": "warn"},
            ],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [
                {"validator_id": "security", "severity": "blocker"},
                {"validator_id": "architecture", "severity": "warn"},
            ],
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["outcomes"] == {
        "security": "pass",
        "quality": "warn",
    }


def test_outcomes_use_newest_validate_when_no_post_execute(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "blocker"}],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "pass"}],
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["outcomes"] == {
        "security": "pass",
    }


def test_events_for_other_tickets_and_plans_are_ignored(tmp_path):
    _write_events(
        tmp_path,
        ("task_merged", {"task_ref": "other", "plan_name": "plan", "merge_sha": "other-task"}),
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "other-plan", "merge_sha": "other-plan"}),
        ("dispatch", {
            "task_ref": "other", "plan_name": "plan",
            "coder": "x", "coder_model": "y",
        }),
        ("dispatch", {
            "task_ref": "1.1_a", "plan_name": "other-plan",
            "coder": "x", "coder_model": "y",
        }),
        ("validate", {
            "task_ref": "other", "plan_name": "plan", "phase": "post_execute",
            "results": [{"validator_id": "security", "severity": "blocker"}],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "other-plan", "phase": "post_execute",
            "results": [{"validator_id": "security", "severity": "blocker"}],
        }),
        # Older events without plan_name still match by task_ref.
        ("task_merged", {"task_ref": "1.1_a", "merge_sha": "legacy"}),
        ("dispatch", {"task_ref": "1.1_a", "coder": "legacy-coder", "coder_model": "m"}),
        ("validate", {
            "task_ref": "1.1_a", "phase": "post_execute",
            "results": [{"validator_id": "security", "severity": "warn"}],
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a") == {
        "merge_sha": "legacy",
        "coder": {"name": "legacy-coder", "model": "m"},
        "outcomes": {"security": "warn"},
    }


def test_unparsable_lines_are_skipped(tmp_path):
    _write_lines(
        tmp_path,
        [
            "not json at all",
            _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="m1"),
            "{broken",
            "[1, 2, 3]",
            _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="m2"),
        ],
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["merge_sha"] == "m2"


def test_missing_log_returns_empty_values(tmp_path):
    assert delivery_for_task(tmp_path, "plan", "1.1_a") == {
        "merge_sha": None,
        "coder": None,
        "outcomes": {},
    }


def test_only_tail_beyond_cap_is_read(tmp_path):
    old = _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="too-old")
    filler = _event("noop", padding="x" * 200)
    repeat = plan_graph_delivery._TAIL_BYTES // len(filler) + 2
    recent = _event("dispatch", task_ref="1.1_a", plan_name="plan", coder="recent")
    _write_lines(tmp_path, [old, *([filler] * repeat), recent])
    log = tmp_path / ".snodo" / "audit.log"
    assert log.stat().st_size > plan_graph_delivery._TAIL_BYTES
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["merge_sha"] is None
    assert result["coder"] == {"name": "recent", "model": None}
