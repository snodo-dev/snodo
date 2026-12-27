"""Tests for validator models in plan-graph delivery facts."""

import json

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


def _write_archive(root, name, lines):
    directory = root / ".snodo"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_models_from_pre_and_post_execute_events(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [
                {"validator_id": "security", "severity": "pass", "model": "model-sec"},
                {"validator_id": "architecture", "severity": "warn", "model": "model-arch"},
            ],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "post_execute",
            "results": [
                {"validator_id": "acceptance", "severity": "pass", "model": "model-acc"},
            ],
        }),
    )
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["models"] == {
        "security": "model-sec",
        "architecture": "model-arch",
        "acceptance": "model-acc",
    }
    assert result["outcomes"] == {"acceptance": "pass"}


def test_newer_validate_event_replaces_older_model(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "pass", "model": "old-model"}],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "warn", "model": "new-model"}],
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["models"] == {
        "security": "new-model",
    }


def test_reused_entry_uses_cache_provenance_question_model(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{
                "validator_id": "meta_spec",
                "severity": "pass",
                "reused": True,
                "cache_provenance": {
                    "key": "k",
                    "question": {"model": "cached-model"},
                    "stored_at": 1,
                },
            }],
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["models"] == {
        "meta_spec": "cached-model",
    }


def test_entry_model_wins_over_cache_provenance_model(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{
                "validator_id": "meta_spec",
                "severity": "pass",
                "model": "fresh-model",
                "reused": True,
                "cache_provenance": {"question": {"model": "cached-model"}},
            }],
        }),
    )
    assert delivery_for_task(tmp_path, "plan", "1.1_a")["models"] == {
        "meta_spec": "fresh-model",
    }


def test_results_entry_without_model_leaves_id_out(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "post_execute",
            "results": [
                {"validator_id": "quality", "severity": "pass"},
                {"validator_id": "acceptance", "severity": "pass", "model": ""},
                {"validator_id": "security", "severity": "pass", "model": "model-sec"},
            ],
        }),
    )
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["models"] == {"security": "model-sec"}


def test_models_from_other_tasks_and_plans_do_not_leak(tmp_path):
    _write_events(
        tmp_path,
        ("validate", {
            "task_ref": "other", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "pass", "model": "other-task"}],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "other-plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "pass", "model": "other-plan"}],
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "architecture", "severity": "pass", "model": "mine"}],
        }),
    )
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["models"] == {"architecture": "mine"}


def test_malformed_lines_and_entries_are_skipped(tmp_path):
    _write_lines(
        tmp_path,
        [
            "not json at all",
            "{broken",
            json.dumps([
                _event("validate", task_ref="1.1_a", plan_name="plan", phase="pre_execute",
                       results=[{"validator_id": "security", "model": "list-result"}]),
            ]),
            _event("validate", task_ref="1.1_a", plan_name="plan", phase="pre_execute",
                   results="not-a-list"),
            _event("validate", task_ref="1.1_a", plan_name="plan", phase="pre_execute",
                   results=[
                       "not-a-dict",
                       {"validator_id": None, "model": "no-id"},
                       {"validator_id": 7, "model": "bad-id"},
                       {"validator_id": "reused_bad", "reused": True,
                        "cache_provenance": "not-a-dict"},
                       {"validator_id": "reused_bad2", "reused": True,
                        "cache_provenance": {"question": "not-a-dict"}},
                       {"validator_id": "reused_bad3", "reused": True,
                        "cache_provenance": {"question": {"model": 5}}},
                       {"validator_id": "architecture", "severity": "pass", "model": "good"},
                   ]),
        ],
    )
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["models"] == {"architecture": "good"}


def test_active_models_win_and_archives_fill_only_missing_ids(tmp_path):
    _write_events(
        tmp_path,
        ("task_merged", {"task_ref": "1.1_a", "plan_name": "plan", "merge_sha": "active"}),
        ("dispatch", {
            "task_ref": "1.1_a", "plan_name": "plan",
            "coder": "active-coder", "coder_model": "active-model",
        }),
        ("validate", {
            "task_ref": "1.1_a", "plan_name": "plan", "phase": "pre_execute",
            "results": [{"validator_id": "security", "severity": "pass", "model": "active-sec"}],
        }),
    )
    _write_archive(tmp_path, "audit.log.2026-w41", [
        _event("validate", task_ref="1.1_a", plan_name="plan", phase="pre_execute",
               results=[
                   {"validator_id": "security", "severity": "pass", "model": "archive-sec"},
                   {"validator_id": "architecture", "severity": "pass", "model": "mid-arch"},
               ]),
        _event("validate", task_ref="1.1_a", plan_name="plan", phase="post_execute",
               results=[{"validator_id": "acceptance", "severity": "pass", "model": "mid-acc"}]),
    ])
    _write_archive(tmp_path, "audit.log.2026-w40", [
        _event("validate", task_ref="1.1_a", plan_name="plan", phase="pre_execute",
               results=[
                   {"validator_id": "architecture", "severity": "pass", "model": "old-arch"},
                   {"validator_id": "adr", "severity": "pass", "model": "old-adr"},
               ]),
    ])
    result = delivery_for_task(tmp_path, "plan", "1.1_a")
    assert result["models"] == {
        "security": "active-sec",
        "architecture": "mid-arch",
        "acceptance": "mid-acc",
        "adr": "old-adr",
    }
