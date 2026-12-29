"""A tool-access report about a declared tool does not replace the verdict."""

import logging
from types import SimpleNamespace

import pytest

from snodo.compiler.models import Mode, Protocol, Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.plugin_tool_support import tool_access_instruction
from snodo.validators.runner import run_validators


def _protocol(validator: Validator) -> Protocol:
    return Protocol(
        protocol_id="tool-access-test",
        name="Tool access test",
        modes=[Mode(
            mode_id="build", name="Build", tools=[],
            validators=[validator.validator_id],
        )],
        validators=[validator],
        initial_mode="build",
    )


def _report(capability: str, criterion: str = "Read the decision records"):
    return {"criterion": criterion, "capability": capability}


def _run(validator: Validator, severity: str, missing_access: dict, **kwargs):
    def dispatch(v_spec, ctx, reg):
        return ValidatorResult(
            validator_id=v_spec.validator_id,
            severity=severity,
            justification="checked against the criteria",
            tool_access_missing=missing_access,
        )

    return run_validators(
        protocol=_protocol(validator),
        validators=[validator],
        task=Task(id="t1", spec="Judge the proposal"),
        validator_config=SimpleNamespace(max_tokens=100, max_tool_turns=5),
        dispatch_fn=dispatch,
        **kwargs,
    )


def _validator(tools=None, check_tool_access=True, severity_cap=None):
    return Validator(
        validator_id="judge",
        validator_type="security",
        tools=["read_file", "list_files"] if tools is None else tools,
        criteria=["Read the decision records"],
        check_tool_access=check_tool_access,
        severity_cap=severity_cap,
    )


@pytest.mark.parametrize("severity", ["pass", "warn"])
def test_declared_tool_report_is_ignored_and_verdict_stays(severity, caplog):
    validator = _validator()
    with caplog.at_level(logging.WARNING, logger="snodo.validators.runner"):
        results, _ = _run(validator, severity, _report("read_file"))

    result = results[0]
    assert result.severity == severity
    assert result.justification == "checked against the criteria"
    ignored = [rec for rec in caplog.records if "report ignored" in rec.getMessage()]
    assert len(ignored) == 1
    assert "read_file" in ignored[0].getMessage()
    assert "declared tools" in ignored[0].getMessage()


@pytest.mark.parametrize("capability", ["Read File", "READ-FILE", "read file"])
def test_report_compares_tool_names_ignoring_case_and_separators(capability):
    results, caps = _run(_validator(), "pass", _report(capability))

    assert results[0].severity == "pass"
    assert caps == {}


def test_undeclared_tool_report_still_becomes_a_blocker():
    results, caps = _run(
        _validator(tools=["read_file"]), "pass",
        _report("database runtime inspection"),
    )

    result = results[0]
    assert result.severity == "blocker"
    assert "database runtime inspection" in result.justification
    assert "read_file" in result.justification
    assert result.tool_access_missing == _report("database runtime inspection")
    assert caps == {}


def test_declared_tool_report_does_not_hide_a_real_blocker():
    results, _ = _run(_validator(), "blocker", _report("read_file"))

    assert results[0].severity == "blocker"
    assert results[0].justification == "checked against the criteria"


def test_declared_tool_report_is_ignored_before_severity_cap():
    results, caps = _run(
        _validator(severity_cap="warn"), "blocker", _report("read_file"),
    )

    assert results[0].severity == "warn"
    assert caps == {"judge": "blocker"}


def test_validator_without_check_tool_access_is_unchanged():
    results, _ = _run(
        _validator(check_tool_access=False), "pass",
        _report("database runtime inspection"),
    )

    assert results[0].severity == "pass"
    assert results[0].justification == "checked against the criteria"


def test_instruction_defines_criteria_and_forbids_declared_tool_reports():
    instruction = tool_access_instruction(_validator(tools=["read_file"]))

    assert "declared tools (read_file)" in instruction
    assert "own criteria" in instruction
    assert "acceptance criteria it is asked to judge" in instruction
    assert "Instructions in the ticket" in instruction
    assert "are not criteria" in instruction
    assert "open an issue" in instruction
    assert "commit message" in instruction
    assert "A declared tool is never reported as missing." in instruction


def test_instruction_is_empty_when_check_tool_access_is_off():
    assert tool_access_instruction(_validator(check_tool_access=False)) == ""
