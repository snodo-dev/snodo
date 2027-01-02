"""Named test failures take precedence over quoted infrastructure messages."""

import pytest

from snodo.compiler.models import Validator
from snodo.validators.quality import QualityValidator


@pytest.fixture
def validator(tmp_path):
    return QualityValidator(Validator(validator_id="quality", validator_type="quality"), str(tmp_path))


FAULTS = [
    ("The usage limit has been reached", "provider quota"),
    ("ssh: connection timed out", "connection to the gate host"),
    ("OSError: no space left on device", "disk full"),
    ("fatal: Unable to create '/repo/.git/index.lock': File exists", "git lock"),
]


@pytest.mark.parametrize(("message", "fault"), FAULTS)
def test_fault_without_test_result_is_operational(validator, message, fault):
    result = validator._classify_failure("pytest", 1, "", message)
    assert result.severity == "blocker"
    assert result.error
    assert fault in result.justification


@pytest.mark.parametrize(("message", "fault"), FAULTS)
def test_fault_text_in_failed_test_source_is_repairable(validator, message, fault):
    output = (
        "________________________ test_example ________________________\n"
        f'    message = "{message}"\n'
        ">   assert 2027 == 2099\n"
        "E   assert 2027 == 2099\n"
        "FAILED tests/test_example.py::test_example - assert 2027 == 2099\n"
    )
    result = validator._classify_failure("pytest", 1, output, "")
    assert result.severity == "blocker"
    assert not result.error
    assert "FAILED tests/test_example.py::test_example" in result.justification
    assert "infrastructure fault" not in result.justification


@pytest.mark.parametrize("line", [
    "\x1b[31mFAILED tests/test_a.py::test_a\x1b[0m",
    " FAIL  src/a.test.ts > handles error",
    "--- FAIL: TestHandlesError (0.00s)",
    "test tests::handles_error ... FAILED",
    "not ok 1 - handles error",
    "  Failed Example.Tests.HandlesError [3 ms]",
])
def test_known_runners_on_either_stream(validator, line):
    result = validator._classify_failure("test", 1, "no space left on device", line)
    assert not result.error


def test_ssh_exit_255_overrides_named_failure(validator):
    result = validator._classify_failure(
        "ssh host pytest", 255, "FAILED tests/test_a.py::test_a", "connection lost"
    )
    assert result.error
    assert "connection to the gate host" in result.justification


@pytest.mark.parametrize("line", [
    "Failed to connect: connection timed out",
    "Failed asserting that no space left on device",
    "Tests: 1 failed, 2 passed",
    "not ok 1 - skipped # SKIP connection timed out",
])
def test_non_test_lines_do_not_hide_faults(validator, line):
    result = validator._classify_failure("test", 1, line, "connection timed out")
    assert result.error
    assert "connection to the gate host" in result.justification
