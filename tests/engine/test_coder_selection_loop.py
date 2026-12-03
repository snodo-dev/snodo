"""The engine binds the selected model when it builds its coder."""
from types import SimpleNamespace

import pytest

from snodo.compiler.models import Mode, Protocol, Validator
from snodo.engine.loop import build_protocol_graph
from snodo.infrastructure.config import CoderConfig, LlmConfig


@pytest.fixture
def loop_setup(tmp_path, monkeypatch):
    import sys

    import snodo.coders
    import snodo.infrastructure.config as config
    import snodo.model_selection_config as model_selection_config

    calls = []
    chooser_calls = []
    progress_lines = []
    candidates = ["base", "other"]
    monkeypatch.setattr(
        config,
        "load_llm_config",
        lambda: LlmConfig(coder=CoderConfig(model="base", models=candidates)),
    )
    policy = SimpleNamespace(selector="jev", objective="balanced", applied_to=["coder"], scorer="off")
    monkeypatch.setattr(
        model_selection_config,
        "load_protocol",
        lambda path: SimpleNamespace(model_selection=policy),
    )
    monkeypatch.setattr(
        "snodo.config.ConfigManager.get_model_selection", lambda self: None
    )
    chooser_choice = SimpleNamespace(model="other", probability=0.8, decided_by="jev")
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", SimpleNamespace())
    monkeypatch.setitem(
        sys.modules,
        "snodo_validator_tool_jev.selector",
        SimpleNamespace(
            choose_model=lambda models, objective, task, **kwargs: (
                chooser_calls.append((list(models), objective, task)) or chooser_choice
            )
        ),
    )
    from snodo.coders.mock import MockAdapter

    monkeypatch.setattr(
        snodo.coders,
        "get_coder",
        lambda name, **kwargs: (calls.append((name, kwargs["model"])) or MockAdapter()),
    )
    monkeypatch.setattr(snodo.coders, "resolve_coder_name", lambda **kwargs: "litellm")
    monkeypatch.setattr(
        "snodo.engine.loop.ProgressRenderer",
        lambda: progress_lines.append,
        raising=False,
    )

    def protocol(mode_model=None, selection=True):
        mode_config = {"model": mode_model} if mode_model else {}
        return Protocol(
            protocol_id="selection-test",
            name="Selection task",
            initial_mode="work",
            modes=[Mode(mode_id="work", name="Work", coder_config=mode_config)],
            validators=[Validator(validator_id="security", validator_type="security", criteria=["check"])],
            model_selection={"selector": "jev", "objective": "balanced", "applied_to": ["coder"]} if selection else None,
        )

    def build(*, model=None, mode_model=None, selection=True):
        return build_protocol_graph(
            protocol(mode_model, selection),
            project_root=str(tmp_path),
            model=model,
            workspace_mcp=object(),
            git_mcp=object(),
            shell_mcp=object(),
        )

    return calls, chooser_calls, build, candidates, progress_lines


def test_build_uses_selected_model(loop_setup):
    calls, chooser, build, _, _ = loop_setup
    build()
    assert calls[-1] == ("litellm", "other")
    assert len(chooser) == 1


def test_explicit_model_wins(loop_setup):
    calls, chooser, build, _, _ = loop_setup
    build(model="cli-choice")
    assert calls[-1] == ("litellm", "cli-choice")
    assert not chooser


def test_mode_model_wins(loop_setup):
    calls, chooser, build, _, _ = loop_setup
    build(mode_model="mode-choice")
    assert calls[-1] == ("litellm", "mode-choice")
    assert not chooser


def test_without_model_selection_keeps_configured_default(loop_setup, monkeypatch):
    calls, chooser, build, _, _ = loop_setup
    monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: None)
    build(selection=False)
    assert calls[-1] == ("litellm", "base")
    assert not chooser


def test_undecided_chooser_falls_back_and_continues(loop_setup, monkeypatch, capsys):
    calls, chooser, build, _, _ = loop_setup
    monkeypatch.setitem(
        __import__("sys").modules,
        "snodo_validator_tool_jev.selector",
        SimpleNamespace(choose_model=lambda *args, **kwargs: SimpleNamespace(decided_by="default", model="base", probability=0.0)),
    )
    build()
    assert calls[-1] == ("litellm", "base")
    assert len(chooser) == 0
    assert capsys.readouterr().err.count("Warning: Jev model selection could not decide") == 1


def test_retry_run_does_not_reselect_model(loop_setup):
    """A retried graph execution reuses the coder selected for that run."""
    _, chooser, build, _, _ = loop_setup
    graph = build().compile()
    initial_state = {
        "task": {"id": "retry-selection", "spec": "Selection task"},
        "current_mode": "work",
        "iteration": 0,
        "stage": "governance",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {},
        "messages": [],
        "summary": "",
    }

    graph.invoke(initial_state)

    # A retry starts the protocol graph again, but coder construction belongs
    # to graph building and must not invoke Jev a second time.
    retry_state = {**initial_state, "task": {**initial_state["task"], "id": "retry-selection-2"}}
    graph.invoke(retry_state)
    assert len(chooser) == 1


def test_provider_prefixed_candidate_reaches_lookup_unchanged(loop_setup, monkeypatch, capsys):
    import sys

    calls, chooser, build, candidates, progress = loop_setup
    chosen = "opencode-cli/provider/model"
    candidates[:] = ["base", chosen]
    monkeypatch.setitem(
        sys.modules,
        "snodo_validator_tool_jev.selector",
        SimpleNamespace(
            choose_model=lambda models, objective, task, **kwargs: SimpleNamespace(
                model=chosen, probability=0.8, decided_by="jev"
            )
        ),
    )
    build()
    assert calls[-1] == ("litellm", chosen)
    assert chooser == []
    assert f"model selected {chosen}" in capsys.readouterr().out
