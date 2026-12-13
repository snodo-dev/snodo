from types import SimpleNamespace

import pytest

from snodo.coder_model_selection import (
    format_coder_model_log_line, resolve_coder_model, resolve_coder_model_with_source,
)


class Config:
    def get_coder_model(self):
        return "configured-default"


class Protocol:
    initial_mode = "start"

    def __init__(self, model=None):
        self.mode = SimpleNamespace(coder_config={"model": model} if model else {})

    def get_mode(self, _mode):
        return self.mode


@pytest.mark.parametrize(
    ("cli_model", "pin", "expected_model", "source"),
    [
        ("cli-choice", "pinned-choice", "cli-choice", "cli"),
        (None, "pinned-choice", "pinned-choice", "pinned"),
        (None, None, "configured-default", "default"),
    ],
)
def test_plan_coder_model_log_identifies_choice_source(cli_model, pin, expected_model, source):
    protocol = Protocol(pin)
    model, actual_source = resolve_coder_model_with_source(cli_model, protocol, Config())

    assert resolve_coder_model(cli_model, protocol, Config()) == expected_model
    assert model == expected_model
    assert actual_source == source
    assert format_coder_model_log_line(model, actual_source) == (
        f"coder model: {expected_model} (source: {source})"
    )


class CoderCandidates:
    pass


def test_sequential_plan_uses_and_logs_jev_choice(monkeypatch, capsys):
    from snodo.cli.commands import plan_run

    candidates = CoderCandidates()
    monkeypatch.setattr(
        "snodo.infrastructure.config.load_llm_config",
        lambda: SimpleNamespace(coder=candidates),
    )
    seen = {}

    def select(root, spec, configured_candidates, default):
        seen.update(root=root, spec=spec, candidates=configured_candidates, default=default)
        return "jev-choice", "jev"

    monkeypatch.setattr(plan_run, "select_coder_model_with_source", select)
    planner = SimpleNamespace(project_root="/project")
    model, source = plan_run._sequential_task_model(planner, "task specification", "default", "default")

    assert (model, source) == ("jev-choice", "jev")
    assert seen == {
        "root": "/project", "spec": "task specification",
        "candidates": candidates, "default": "default",
    }
    assert format_coder_model_log_line(model, source) == "coder model: jev-choice (source: jev)"
    assert capsys.readouterr().out == ""


def test_sequential_plan_logs_same_model_choice_as_jev(monkeypatch):
    from snodo.cli.commands import plan_run

    monkeypatch.setattr(
        "snodo.infrastructure.config.load_llm_config",
        lambda: SimpleNamespace(coder=CoderCandidates()),
    )
    monkeypatch.setattr(
        plan_run, "select_coder_model_with_source",
        lambda *_args: ("configured-default", "jev"),
    )
    model, source = plan_run._sequential_task_model(
        SimpleNamespace(project_root="/project"), "task", "configured-default", "default"
    )

    assert format_coder_model_log_line(model, source) == (
        "coder model: configured-default (source: jev)"
    )


def test_sequential_plan_selection_failure_falls_back_with_warning(monkeypatch, capsys):
    from snodo.cli.commands import plan_run

    class Candidates:
        def model_names(self):
            return ["candidate-a", "candidate-b"]

        def model_notes(self):
            return {}

    selection = SimpleNamespace(
        selector="jev", applied_to=["coder"], objective="choose", scorer="off"
    )
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda _root: (selection, None),
    )
    monkeypatch.setattr(
        "snodo_validator_tool_jev.selector.choose_model",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("unavailable")),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.config.load_llm_config",
        lambda: SimpleNamespace(coder=Candidates()),
    )
    model, source = plan_run._sequential_task_model(
        SimpleNamespace(project_root="/project"), "task", "configured-default", "default"
    )

    assert (model, source) == ("configured-default", "default")
    assert "Warning: Jev model selection could not decide" in capsys.readouterr().err


@pytest.mark.parametrize(("model", "source"), [("cli-choice", "cli"), ("pinned-choice", "pinned")])
def test_sequential_plan_model_pins_bypass_jev(monkeypatch, model, source):
    from snodo.cli.commands import plan_run

    def unexpected(*_args):
        pytest.fail("Jev selection should not run for a pinned model")

    monkeypatch.setattr(plan_run, "select_coder_model_with_source", unexpected)
    assert plan_run._sequential_task_model(
        SimpleNamespace(project_root="/project"), "task", model, source
    ) == (model, source)
