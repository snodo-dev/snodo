"""Tests for building an orchestrator's agent card."""

from copy import deepcopy

from snodo.orchestrator_card import build_agent_card


def test_card_has_documented_fields():
    record = {
        "id": "orch-1",
        "name": "Night Shift",
        "project_name": "widgets",
        "last_seen": "2026-12-21T10:00:00Z",
    }
    card = build_agent_card(record, "1.2.3")

    assert card["name"] == "Night Shift - widgets"
    assert card["description"] == "An orchestrator working on widgets through snodo."
    assert card["version"] == "1.2.3"
    assert card["supportedInterfaces"] == []
    assert card["capabilities"] == {"streaming": False, "pushNotifications": False}
    assert card["defaultInputModes"] == ["text/plain"]
    assert card["defaultOutputModes"] == ["text/plain"]
    assert len(card["skills"]) == 1
    skill = card["skills"][0]
    assert skill["id"] == "message"
    assert skill["name"]
    assert skill["description"] == "Receives text messages through the snodo mailbox."
    assert skill["tags"] == []
    assert card["metadata"] == {
        "orchestratorId": "orch-1",
        "lastSeen": "2026-12-21T10:00:00Z",
    }


def test_card_ignores_extra_record_keys_and_does_not_mutate_record():
    record = {
        "id": "orch-1",
        "name": "Night Shift",
        "project_name": "widgets",
        "last_seen": "2026-12-21T10:00:00Z",
        "secret": "must not leak",
        "extra": {"nested": True},
    }
    before = deepcopy(record)

    card = build_agent_card(record, "1.2.3")

    assert record == before
    assert "secret" not in card
    assert "extra" not in card
    assert card["metadata"] == {
        "orchestratorId": "orch-1",
        "lastSeen": "2026-12-21T10:00:00Z",
    }
