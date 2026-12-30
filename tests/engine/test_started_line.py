"""A command-only check names no model in its started line or its result."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult, result_record
from snodo.validators.runner import run_validators


def _protocol(validator):
    protocol = MagicMock()
    protocol.get_mode.return_value = MagicMock(
        name="producer",
        tools=[],
        transitions={},
        validators=[validator.validator_id],
    )
    return protocol


def _run(validator, monkeypatch, *, default_model="m5/mistral5-nano"):
    import snodo.model_selection_config

    monkeypatch.setattr(
        snodo.model_selection_config,
        "resolve_model_selection",
        lambda _root: (None, None),
    )
    narration = []

    def dispatch(v, _ctx, _reg):
        return ValidatorResult(
            validator_id=v.validator_id, severity="pass", justification="ok"
        )

    results, _ = run_validators(
        protocol=_protocol(validator),
        validators=[validator],
        task=Task(id="t1", spec="do the thing"),
        phase="pre_execute",
        default_model=default_model,
        validator_config=SimpleNamespace(max_tokens=100, max_tool_turns=2),
        current_mode="producer",
        dispatch_fn=dispatch,
        progress_cb=narration.append,
    )
    return results[0], narration


def test_command_only_check_names_no_model_in_started_line_or_result(monkeypatch):
    validator = Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="pre_execute",
        criteria=["Run the tests"],
        tools=[],
    )

    result, narration = _run(validator, monkeypatch)

    assert "    quality: started" in narration
    assert not any("(model " in line for line in narration), narration
    assert result.model is None
    assert "model" not in result_record(result)


def test_model_check_keeps_its_model_in_started_line_and_result(monkeypatch):
    validator = Validator(
        validator_id="security",
        validator_type="security",
        evaluation_phase="pre_execute",
        criteria=["Check the change"],
        tools=[],
    )

    result, narration = _run(validator, monkeypatch)

    assert "    security: started (model m5/mistral5-nano)" in narration
    assert result.model == "m5/mistral5-nano"
    assert result_record(result)["model"] == "m5/mistral5-nano"
