"""Tests for validator models in the plan graph."""

from pathlib import Path

import yaml

from snodo.infrastructure import (
    plan_graph_delivery,
    plan_graph_validators,
    validator_model_fallback,
)
from snodo.infrastructure.plan_graph import build_plan_graph
from snodo.infrastructure.validator_model_fallback import NO_MODEL_TESTS

TASK = "1.1_a"


def _write_plan(root: Path) -> None:
    directory = root / ".snodo" / "plans" / "example"
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "name": "example",
        "intent": "Build it",
        "waves": [{"id": 1, "tasks": [TASK]}],
    }
    (directory / "plan.yml").write_text(yaml.safe_dump(data), encoding="utf-8")


def _write_protocol(root: Path, validators) -> None:
    directory = root / ".snodo"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "protocol.yml").write_text(
        yaml.safe_dump({"validators": validators}), encoding="utf-8"
    )


def _patch_task(
    monkeypatch,
    raw_validators,
    *,
    outcomes=None,
    models=None,
    job_id="job_1",
):
    monkeypatch.setattr(
        plan_graph_validators,
        "validators_for_task",
        lambda *args: (job_id, raw_validators),
    )
    monkeypatch.setattr(
        plan_graph_delivery,
        "delivery_for_task",
        lambda *args: {
            "merge_sha": None,
            "coder": None,
            "outcomes": outcomes or {},
            "models": models or {},
        },
    )


def _task(root: Path):
    graph = build_plan_graph(root, "example")
    return graph["waves"][0]["tasks"][0]


def test_quality_shows_no_model_tests_even_with_usage_or_event_model(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "quality", "validator_type": "quality"}],
    )
    _patch_task(
        monkeypatch,
        [
            {
                "id": "quality",
                "category": "quality",
                "model": "usage-model",
                "decided_by": "default",
                "probability": None,
            }
        ],
        models={"quality": "event-model"},
    )
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "quality",
            "category": "quality",
            "model": NO_MODEL_TESTS,
            "decided_by": "default",
            "probability": None,
            "outcome": None,
        }
    ]
    assert task["validators"][0]["model"] == "no model (tests)"


def test_quality_with_only_event_model_still_shows_no_model_tests(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "quality", "validator_type": "quality"}],
    )
    _patch_task(monkeypatch, [], models={"quality": "event-model"})
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "quality",
            "category": "quality",
            "model": NO_MODEL_TESTS,
            "decided_by": None,
            "probability": None,
            "outcome": None,
        }
    ]


def test_architecture_without_usage_shows_delivery_model_and_gets_entry(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [
            {"validator_id": "architecture", "validator_type": "architecture"},
            {"validator_id": "security", "validator_type": "security"},
        ],
    )
    _patch_task(
        monkeypatch,
        [],
        outcomes={"architecture": "warn"},
        models={"architecture": "arch-model"},
    )
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "architecture",
            "category": "architecture",
            "model": "arch-model",
            "decided_by": None,
            "probability": None,
            "outcome": "warn",
        }
    ]


def test_delivery_model_only_id_gets_entry_with_null_outcome(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "meta_spec", "validator_type": "architecture"}],
    )
    _patch_task(monkeypatch, [], models={"meta_spec": "cached-model"})
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "meta_spec",
            "category": "architecture",
            "model": "cached-model",
            "decided_by": None,
            "probability": None,
            "outcome": None,
        }
    ]


def test_usage_model_is_kept_and_not_replaced_by_event_model(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "security", "validator_type": "security"}],
    )
    _patch_task(
        monkeypatch,
        [
            {
                "id": "security",
                "category": "security",
                "model": "usage-model",
                "decided_by": "jev",
                "probability": 0.8,
            }
        ],
        outcomes={"security": "pass"},
        models={"security": "event-model"},
    )
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "security",
            "category": "security",
            "model": "usage-model",
            "decided_by": "jev",
            "probability": 0.8,
            "outcome": "pass",
        }
    ]


def test_cache_served_meta_spec_shows_original_model_from_delivery(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "meta-spec", "validator_type": "architecture"}],
    )
    _patch_task(
        monkeypatch,
        [],
        outcomes={"meta-spec": "pass"},
        models={"meta-spec": "provider/cached-model"},
    )
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "meta-spec",
            "category": "architecture",
            "model": "cached-model",
            "decided_by": None,
            "probability": None,
            "outcome": "pass",
        }
    ]


def test_category_is_filled_from_protocol_file_when_entry_has_none(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "adr", "validator_type": "architecture"}],
    )
    _patch_task(
        monkeypatch,
        [
            {
                "id": "adr",
                "category": None,
                "model": "usage-model",
                "decided_by": "jev",
                "probability": 0.5,
            }
        ],
    )
    task = _task(tmp_path)
    assert task["validators"][0]["category"] == "architecture"


def test_missing_protocol_and_empty_delivery_leave_existing_behaviour(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    raw = [
        {
            "id": "security",
            "category": "security",
            "model": "usage-sec",
            "decided_by": "jev",
            "probability": 0.8,
        },
        {
            "id": "quality",
            "category": "quality",
            "model": "usage-quality",
            "decided_by": "default",
            "probability": None,
        },
    ]
    monkeypatch.setattr(
        plan_graph_validators,
        "validators_for_task",
        lambda *args: ("job_1", raw),
    )
    monkeypatch.setattr(
        plan_graph_delivery,
        "delivery_for_task",
        lambda *args: {},
    )
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "security",
            "category": "security",
            "model": "usage-sec",
            "decided_by": "jev",
            "probability": 0.8,
            "outcome": None,
        },
        {
            "id": "quality",
            "category": "quality",
            "model": "usage-quality",
            "decided_by": "default",
            "probability": None,
            "outcome": None,
        },
    ]


def test_protocol_reader_failure_leaves_existing_list(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    raw = [
        {
            "id": "quality",
            "category": "quality",
            "model": "usage-quality",
            "decided_by": "default",
            "probability": None,
        }
    ]
    _patch_task(monkeypatch, raw, outcomes={"architecture": "warn"})

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(validator_model_fallback, "protocol_validator_types", fail)
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "quality",
            "category": "quality",
            "model": "usage-quality",
            "decided_by": "default",
            "probability": None,
            "outcome": None,
        },
        {
            "id": "architecture",
            "category": None,
            "model": None,
            "decided_by": None,
            "probability": None,
            "outcome": "warn",
        },
    ]


def test_delivery_failure_leaves_existing_list(tmp_path, monkeypatch):
    _write_plan(tmp_path)
    _write_protocol(
        tmp_path,
        [{"validator_id": "quality", "validator_type": "quality"}],
    )
    raw = [
        {
            "id": "quality",
            "category": "quality",
            "model": "usage-quality",
            "decided_by": "default",
            "probability": None,
        }
    ]
    monkeypatch.setattr(
        plan_graph_validators,
        "validators_for_task",
        lambda *args: ("job_1", raw),
    )

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(plan_graph_delivery, "delivery_for_task", fail)
    task = _task(tmp_path)
    assert task["validators"] == [
        {
            "id": "quality",
            "category": "quality",
            "model": "usage-quality",
            "decided_by": "default",
            "probability": None,
            "outcome": None,
        }
    ]
