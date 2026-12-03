"""The engine binds the selected model when it builds its coder."""
from types import SimpleNamespace

import pytest

from snodo.compiler.models import Mode, Protocol, Validator
from snodo.engine.loop import build_protocol_graph
from snodo.infrastructure.config import CoderConfig, LlmConfig


@pytest.fixture
def loop_setup(tmp_path, monkeypatch):
    import snodo.coders
    import snodo.infrastructure.config as config
    import snodo.coder_model_selection as selection

    calls = []
    monkeypatch.setattr(config, "load_llm_config", lambda: LlmConfig(coder=CoderConfig(model="base", models=["base", "other"])))
    # Install a hermetic chooser stand-in regardless of test order.
    monkeypatch.setattr(selection, "select_coder_model", lambda root, task, candidates, default, explicit_model=None, progress=None: (calls.append((root, task, candidates, default, explicit_model)) or (explicit_model or "other")))
    real_get = snodo.coders.get_coder
    from snodo.coders.mock import MockAdapter
    monkeypatch.setattr(snodo.coders, "get_coder", lambda name, **kwargs: (calls.append((name, kwargs["model"])) or MockAdapter()))
    monkeypatch.setattr(snodo.coders, "resolve_coder_name", lambda **kwargs: "litellm")

    def protocol(mode_model=None):
        config = {"model": mode_model} if mode_model else {}
        return Protocol(
            protocol_id="selection-test", name="Selection task", initial_mode="work",
            modes=[Mode(mode_id="work", name="Work", coder_config=config)],
            validators=[Validator(validator_id="security", validator_type="security", criteria=["check"])],
        )

    def build(*, model=None, mode_model=None):
        return build_protocol_graph(protocol(mode_model), project_root=str(tmp_path), model=model,
                                    workspace_mcp=object(), git_mcp=object(), shell_mcp=object())

    return calls, build


def test_build_uses_selected_model(loop_setup):
    calls, build = loop_setup
    build()
    assert calls[-1] == ("litellm", "other")


def test_explicit_model_wins(loop_setup):
    calls, build = loop_setup
    build(model="cli-choice")
    assert calls[-1] == ("litellm", "cli-choice")


def test_mode_model_wins(loop_setup):
    calls, build = loop_setup
    build(mode_model="mode-choice")
    assert calls[-1] == ("litellm", "mode-choice")
