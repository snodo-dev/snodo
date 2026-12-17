"""Tests for the checked-in demo arm protocols."""

from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

ROOT = Path(__file__).parents[1]
ARMS = ROOT / "demo" / "arms"
GOVERNED_PATH = ARMS / "governed.yml"
BARE_PATH = ARMS / "bare.yml"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _producer_mode(protocol: dict) -> dict:
    return next(
        mode
        for mode in protocol["modes"]
        if mode["mode_id"] == protocol["initial_mode"]
    )


@pytest.mark.parametrize("path", [GOVERNED_PATH, BARE_PATH])
def test_arm_declares_coder_limits(path):
    protocol = _load(path)
    producer = _producer_mode(protocol)
    assert producer["coder_config"] == {
        "max_tool_turns": 100,
        "timeout_seconds": 7200,
        "silence_timeout_seconds": 600,
    }


@pytest.mark.parametrize("path", [GOVERNED_PATH, BARE_PATH])
def test_arm_declares_validator_max_tool_turns(path):
    protocol = _load(path)
    assert protocol["validators"]
    for validator in protocol["validators"]:
        assert validator["max_tool_turns"] == 40, validator["validator_id"]


def test_bare_differs_from_governed_only_in_producer_validators_and_recovery_depth():
    governed = _load(GOVERNED_PATH)
    bare = _load(BARE_PATH)
    governed_producer = _producer_mode(governed)
    bare_producer = _producer_mode(bare)

    assert bare_producer["validators"] == ["triage"]
    assert bare["execution"]["max_recovery_depth"] == 0

    governed_producer["validators"] = bare_producer["validators"]
    governed["execution"]["max_recovery_depth"] = 0
    assert bare == governed


def test_arms_validate_with_snodo_when_available():
    if shutil.which("snodo") is None:
        pytest.skip("snodo command is not available")
    for path in (GOVERNED_PATH, BARE_PATH):
        result = subprocess.run(  # noqa: S603
            ["snodo", "protocol", "validate", str(path)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
