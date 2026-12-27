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
        "models": {},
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
        "models": {},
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


def _write_archive(root, name, lines):
    directory = root / ".snodo"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_merge_coder_and_outcomes_found_only_in_archive(tmp_path):
    _write_events(tmp_path, ("noop", {"padding": "x"}))
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="archived"),
        _event("dispatch", task_ref="1.1_a", plan_name="plan", coder="c", coder_model="m"),
        _event(
            "validate",
            task_ref="1.1_a", plan_name="plan", phase="post_execute",
            results=[{"validator_id": "security", "severity": "pass"}],
        ),
    ])
    assert delivery_for_task(tmp_path, "plan", "1.1_a") == {
        "merge_sha": "archived",
        "coder": {"name": "c", "model": "m"},
        "outcomes": {"security": "pass"},
        "models": {},
    }


def test_active_log_wins_over_older_archive_event(tmp_path):
    _write_events(
        tmp_path,
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "plan", "merge_sha": "active"}),
        ("dispatch", {
            "task_ref": "1.1_a", "plan_name": "plan",
            "coder": "active-coder", "coder_model": "active-model",
        }),
    )
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="archive"),
        _event(
            "dispatch",
            task_ref="1.1_a", plan_name="plan",
            coder="archive-coder", coder_model="archive-model",
        ),
        _event(
            "validate",
            task_ref="1.1_a", plan_name="plan", phase="post_execute",
            results=[{"validator_id": "quality", "severity": "warn"}],
        ),
    ])
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["merge_sha"] == "active"
    assert result["coder"] == {"name": "active-coder", "model": "active-model"}
    assert result["outcomes"] == {"quality": "warn"}


def test_newer_archive_wins_over_older_archive(tmp_path):
    _write_events(tmp_path, ("noop", {"padding": "x"}))
    _write_archive(tmp_path, "audit.log.2026-w41", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="older"),
    ])
    _write_archive(tmp_path, "audit.log.2026-w42", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="newer"),
    ])
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["merge_sha"] == "newer"


def test_post_execute_outcomes_in_archive_beat_active_non_post(tmp_path):
    _write_events(tmp_path, (
        "validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "blocker"}],
        },
    ))
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event(
            "validate",
            task_ref="1.1_a", plan_name="plan", phase="post_execute",
            results=[{"validator_id": "security", "severity": "pass"}],
        ),
    ])
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["outcomes"] == {"security": "pass"}


def test_no_archive_opened_when_active_tail_settles_all_facts(tmp_path, monkeypatch):
    _write_events(
        tmp_path,
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "plan", "merge_sha": "active"}),
        ("dispatch", {
            "task_ref": "1.1_a", "plan_name": "plan",
            "coder": "active-coder", "coder_model": "active-model",
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "post_execute",
            "results": [{"validator_id": "security", "severity": "pass"}],
        }),
    )
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="archive"),
    ])
    read = []
    original = plan_graph_delivery._tail_lines

    def recording(path):
        read.append(path.name)
        return original(path)

    listed = []
    monkeypatch.setattr(plan_graph_delivery, "_tail_lines", recording)
    monkeypatch.setattr(
        plan_graph_delivery,
        "list_audit_archives",
        lambda *args, **kwargs: listed.append(True) or [],
    )
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result == {
        "merge_sha": "active",
        "coder": {"name": "active-coder", "model": "active-model"},
        "outcomes": {"security": "pass"},
        "models": {},
    }
    assert read == ["audit.log"]
    assert listed == []


def test_unreadable_archive_is_ignored(tmp_path, monkeypatch):
    _write_events(tmp_path, ("noop", {"padding": "x"}))
    _write_archive(tmp_path, "audit.log.2026-w42", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="unreadable"),
    ])
    _write_archive(tmp_path, "audit.log.2026-w41", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="readable"),
    ])
    original = plan_graph_delivery._tail_lines

    def failing(path):
        if path.name == "audit.log.2026-w42":
            raise PermissionError("unreadable archive")
        return original(path)

    monkeypatch.setattr(plan_graph_delivery, "_tail_lines", failing)
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["merge_sha"] == "readable"


def test_archive_count_is_capped_at_helper_maximum(tmp_path, monkeypatch):
    _write_events(tmp_path, ("noop", {"padding": "x"}))
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="outside-cap"),
    ])
    _write_archive(tmp_path, "audit.log.2026-w41", [
        _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="fourth-newest"),
    ])
    _write_archive(tmp_path, "audit.log.2026-w42", [])
    _write_archive(tmp_path, "audit.log.2026-w43", [])
    _write_archive(tmp_path, "audit.log.2026-w44", [
        _event("dispatch", task_ref="1.1_a", plan_name="plan", coder="newest-coder"),
    ])
    read = []
    original = plan_graph_delivery._tail_lines

    def recording(path):
        read.append(path.name)
        return original(path)

    monkeypatch.setattr(plan_graph_delivery, "_tail_lines", recording)
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["merge_sha"] is None
    assert result["coder"] == {"name": "newest-coder", "model": None}
    assert read == [
        "audit.log",
        "audit.log.2026-w44",
        "audit.log.2026-w43",
        "audit.log.2026-w42",
    ]


def test_archive_tail_drops_partial_first_line_and_is_bounded(tmp_path):
    _write_events(tmp_path, ("noop", {"padding": "x"}))
    old = _event("task_merged", task_ref="1.1_a", plan_name="plan", merge_sha="too-old")
    filler = _event("noop", padding="x" * 200)
    repeat = plan_graph_delivery._TAIL_BYTES // len(filler) + 2
    recent = _event("dispatch", task_ref="1.1_a", plan_name="plan", coder="recent")
    _write_archive(tmp_path, "audit.log.2026-w40", [old, *([filler] * repeat), recent])
    archive = tmp_path / ".snodo" / "audit.log.2026-w40"
    assert archive.stat().st_size > plan_graph_delivery._TAIL_BYTES
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["merge_sha"] is None
    assert result["coder"] == {"name": "recent", "model": None}


def test_archive_listing_failure_keeps_active_facts(tmp_path, monkeypatch):
    _write_events(
        tmp_path,
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "plan", "merge_sha": "active"}),
    )
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event("dispatch", task_ref="1.1_a", plan_name="plan", coder="archive"),
    ])

    def failing(*args, **kwargs):
        raise OSError("listing failed")

    monkeypatch.setattr(plan_graph_delivery, "list_audit_archives", failing)
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["merge_sha"] == "active"
    assert result["coder"] is None
