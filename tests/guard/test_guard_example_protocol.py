"""Checks for the shipped business-card guard protocol example."""

import json
from pathlib import Path

import yaml

from snodo.protocols import load_protocol


ROOT = Path(__file__).resolve().parents[2]
YAML_PATH = ROOT / "examples" / "guard" / "protocol.yml"
JSON_PATH = ROOT / "examples" / "guard" / "protocol.json"


def test_guard_example_protocol_loads_and_matches_json() -> None:
    """The YAML example verifies and its JSON form contains identical data."""
    protocol = load_protocol(YAML_PATH)

    assert protocol is not None
    assert json.loads(JSON_PATH.read_text()) == yaml.safe_load(YAML_PATH.read_text())
    assert all(not validator.tools and not validator.validator_tools for validator in protocol.validators)
    assert {validator.evaluation_phase for validator in protocol.validators} == {
        "pre_execute",
        "post_execute",
    }
    assert len([v for v in protocol.validators if v.evaluation_phase == "pre_execute"]) >= 2
    assert len([v for v in protocol.validators if v.evaluation_phase == "post_execute"]) >= 2
