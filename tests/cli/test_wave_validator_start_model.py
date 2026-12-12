from functools import partial

from types import SimpleNamespace

import pytest

from snodo.cli.commands import plan_run
from snodo.compiler.models import Validator
from snodo.core.interfaces import ValidatorResult
from snodo.engine.validators import ValidatorRunner


@pytest.mark.parametrize("pinned_model", ["judge-pinned", None])
def test_wave_validator_start_line_shows_effective_model(monkeypatch, capsys, pinned_model):
    validator = Validator(
        validator_id="architecture", validator_type="architecture", scope="wave",
        evaluation_phase="pre_execute", model=pinned_model,
    )

    class Protocol:
        initial_mode = "build"
        disagreement_policy = "any"

        def get_mode(self, _mode):
            return SimpleNamespace(
                validators=["architecture"], name="build", tools=[], transitions={},
            )

        def get_validator(self, _validator_id):
            return validator

    monkeypatch.setattr(
        ValidatorRunner, "_dispatch_one",
        lambda self, v, ctx, _reg: ValidatorResult(
            validator_id=v.validator_id, severity="pass", justification="ok",
        ),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.config.load_llm_config",
        lambda: SimpleNamespace(validator=SimpleNamespace(
            max_tokens=1000, max_tool_turns=1, fallback=None,
            model_names=lambda: [], model_notes=lambda: {},
        )),
    )
    monkeypatch.setattr(
        "snodo.validators.runner.resolve_validator_completion",
        lambda: (partial(lambda *_: "unused"), "judge-default", None),
    )

    plan_run._evaluate_wave_validators(Protocol(), "build", 1, ["wave task"])

    expected_model = pinned_model or "judge-default"
    assert f"architecture: started (model {expected_model})" in capsys.readouterr().err
