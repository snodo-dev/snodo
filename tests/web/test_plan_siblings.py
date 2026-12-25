"""Tests for the read-only sibling plan reader."""

import json
from unittest.mock import Mock

import pytest
import yaml

from snodo.infrastructure import plan_siblings as infrastructure_plan_siblings
from snodo.infrastructure.intent_store import IntentStore
from snodo.web import plan_siblings


def _plan(root, name, ref, status):
    directory = root / ".snodo" / "plans" / name
    directory.mkdir(parents=True)
    (directory / "plan.yml").write_text(yaml.safe_dump({
        "name": name, "intent": "example", "intent_ref": ref,
        "waves": [{"id": "w1", "tasks": ["task"]}],
    }))
    (directory / "status.json").write_text(json.dumps({"tasks": {"task": {"status": status}}}))


def test_siblings_sorted_with_delivery_and_selected_excluded(tmp_path, monkeypatch):
    ref = IntentStore(tmp_path).record("Intent")["id"]
    for name, status in (("zebra", "blocked"), ("selected", "running"), ("alpha", "pending")):
        _plan(tmp_path, name, ref, status)
    delivery = Mock(return_value={"alpha": "in_main", "zebra": "not_in_main"})
    monkeypatch.setattr(infrastructure_plan_siblings, "plans_delivery", delivery)

    assert plan_siblings.sibling_plans(tmp_path, "selected", ref) == {
        "intent_known": True,
        "siblings": [
            {"name": "alpha", "status_counts": {"pending": 1}, "delivery": "in_main"},
            {"name": "zebra", "status_counts": {"blocked": 1}, "delivery": "not_in_main"},
        ],
    }
    delivery.assert_called_once_with(tmp_path)


@pytest.mark.parametrize("ref", [None, "", "unknown", "../malformed"])
def test_missing_unknown_or_malformed_intent(tmp_path, ref, monkeypatch):
    delivery = Mock()
    monkeypatch.setattr(infrastructure_plan_siblings, "plans_delivery", delivery)
    assert plan_siblings.sibling_plans(tmp_path, "selected", ref) == {
        "intent_known": False, "siblings": [],
    }
    delivery.assert_not_called()


def test_read_failure_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(infrastructure_plan_siblings, "plans_for_intent", Mock(side_effect=OSError("read failure")))
    assert plan_siblings.sibling_plans(tmp_path, "selected", "intent") == {
        "intent_known": False, "siblings": [],
    }


def test_delivery_failure_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(infrastructure_plan_siblings, "plans_for_intent", Mock(return_value=[]))
    monkeypatch.setattr(infrastructure_plan_siblings, "plans_delivery", Mock(side_effect=OSError("read failure")))
    assert plan_siblings.sibling_plans(tmp_path, "selected", "intent") == {
        "intent_known": False, "siblings": [],
    }
