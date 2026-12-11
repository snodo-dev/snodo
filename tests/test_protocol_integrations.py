"""Validation for project-declared integration targets."""

import pytest
from pydantic import ValidationError

from snodo.compiler.models import IntegrationTarget, Mode, Protocol, Validator


def make_protocol(**kwargs):
    return Protocol(
        protocol_id="integrations_test",
        name="Integrations test",
        modes=[Mode(mode_id="build", name="Build")],
        validators=[Validator(validator_id="security", validator_type="security")],
        initial_mode="build",
        **kwargs,
    )


def test_protocol_without_integrations_remains_valid():
    assert make_protocol().integrations == []


def test_multiple_named_targets_can_use_same_plugin():
    protocol = make_protocol(integrations=[
        {"category": "trackers", "plugin": "jira", "name": "backend", "settings": {"project": "BACK"}},
        {"category": "trackers", "plugin": "jira", "name": "frontend", "settings": {"project": "FRONT"}},
    ])
    assert [target.name for target in protocol.integrations] == ["backend", "frontend"]
    assert all(target.enabled for target in protocol.integrations)


def test_duplicate_integration_target_is_rejected():
    target = {"category": "trackers", "plugin": "jira", "name": "default"}
    with pytest.raises(ValidationError, match="unique"):
        make_protocol(integrations=[target, target])


def test_empty_plugin_is_rejected():
    with pytest.raises(ValidationError):
        IntegrationTarget(category="trackers", plugin="")


def test_unsafe_integration_name_is_rejected():
    with pytest.raises(ValidationError, match="integration name"):
        IntegrationTarget(category="trackers", plugin="jira", name="../secret")


def test_enabled_defaults_to_true():
    target = IntegrationTarget(category="trackers", plugin="jira")
    assert target.name == "default"
    assert target.enabled is True
