from types import SimpleNamespace

import pytest

from snodo.cli.commands import plan_run


@pytest.mark.parametrize(("pinned_model", "expected_model"), [("judge-pinned", "judge-pinned"), (None, "judge-default")])
def test_wave_validator_start_line_shows_effective_model(monkeypatch, capsys, pinned_model, expected_model):
    validator = SimpleNamespace(validator_id="architecture", scope="wave", evaluation_phase="pre_execute", model=pinned_model)

    class Protocol:
        initial_mode = "build"
        disagreement_policy = "any"

        def get_mode(self, _mode):
            return SimpleNamespace(validators=["architecture"])

        def get_validator(self, _validator_id):
            return validator

    class Runner:
        def __init__(self, **_kwargs):
            pass

        def run(self, _task, _validators, _shell, **kwargs):
            model = pinned_model or "judge-default"
            kwargs["progress_cb"](f"    architecture: started (model {model})")
            return [SimpleNamespace(validator_id="architecture", severity="pass", justification="ok", error=False, model_dump=lambda: {})]

    monkeypatch.setattr(plan_run, "__name__", plan_run.__name__)
    monkeypatch.setitem(__import__("sys").modules, "snodo.engine.validators", SimpleNamespace(ValidatorRunner=Runner))
    monkeypatch.setitem(__import__("sys").modules, "snodo.validators.runner", SimpleNamespace(resolve_validator_completion=lambda: (lambda *_: "", "judge-default", None)))
    monkeypatch.setitem(__import__("sys").modules, "snodo.infrastructure.config", SimpleNamespace(load_llm_config=lambda: SimpleNamespace(validator=None)))

    plan_run._evaluate_wave_validators(Protocol(), "build", 1, ["wave task"])

    assert f"architecture: started (model {expected_model})" in capsys.readouterr().err
