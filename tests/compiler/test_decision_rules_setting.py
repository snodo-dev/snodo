"""Tests for the optional top-level decision_rules protocol setting."""

import json

import pytest
from pydantic import ValidationError

from snodo.compiler.models import Mode, Protocol, Validator


def _protocol(**overrides):
    data = {
        "protocol_id": "decision_rules_proto",
        "name": "Decision Rules Protocol",
        "modes": [Mode(mode_id="start", name="Start")],
        "validators": [Validator(validator_id="v1", validator_type="security")],
        "initial_mode": "start",
    }
    data.update(overrides)
    return Protocol(**data)


def test_decision_rules_is_optional():
    protocol = _protocol()
    assert protocol.decision_rules is None


@pytest.mark.parametrize(
    "value",
    [
        "docs/decisions/adr_protocol_rules.yml",
        "docs/decisions/adr_protocol_rules.yaml",
        "adr_protocol_rules.yml",
    ],
)
def test_decision_rules_accepts_relative_yaml_paths(value):
    protocol = _protocol(decision_rules=value)
    assert protocol.decision_rules == value


@pytest.mark.parametrize(
    "value",
    [
        "/tmp/adr_protocol_rules.yml",
        "C:/adr_protocol_rules.yml",
        "C:\\adr_protocol_rules.yml",
    ],
)
def test_decision_rules_rejects_absolute_paths(value):
    with pytest.raises(ValidationError, match="decision_rules"):
        _protocol(decision_rules=value)


@pytest.mark.parametrize(
    "value",
    [
        "../adr_protocol_rules.yml",
        "docs/../../adr_protocol_rules.yml",
        "..\\adr_protocol_rules.yml",
    ],
)
def test_decision_rules_rejects_paths_that_leave_the_project(value):
    with pytest.raises(ValidationError, match="decision_rules"):
        _protocol(decision_rules=value)


@pytest.mark.parametrize(
    "value",
    [
        "docs/decisions/adr_protocol_rules.md",
        "docs/decisions/adr_protocol_rules.json",
        "docs/decisions/adr_protocol_rules.yml.txt",
        "docs/decisions/adr_protocol_rules",
    ],
)
def test_decision_rules_rejects_wrong_endings(value):
    with pytest.raises(ValidationError, match="decision_rules"):
        _protocol(decision_rules=value)


def test_protocol_without_decision_rules_is_written_out_unchanged():
    protocol = _protocol()
    dumped = protocol.model_dump()
    assert "decision_rules" not in dumped
    assert "decision_rules" not in json.loads(protocol.model_dump_json())
    # The setting is omitted from serialized output rather than written as null.
    assert dumped == _protocol().model_dump()


def test_protocol_with_decision_rules_serializes_the_setting():
    value = "docs/decisions/adr_protocol_rules.yml"
    protocol = _protocol(decision_rules=value)
    assert protocol.model_dump()["decision_rules"] == value
    assert json.loads(protocol.model_dump_json())["decision_rules"] == value
