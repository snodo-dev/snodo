from datetime import timedelta
from types import SimpleNamespace

from snodo.coder_model_selection import resolve_coder_model_with_source, select_coder_model_with_source
from snodo.infrastructure import coder_rest


def test_fallback_shared_across_projects_and_all_rest(monkeypatch, tmp_path):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    import snodo.model_selection_config as config
    monkeypatch.setattr(config, "resolve_model_selection", lambda path: (None, None))
    coder_rest.rest_after_failure("a", Exception("credits exhausted"))
    cfg = SimpleNamespace(fallback=["b", "c"])
    lines = []
    for project in ("one", "two"):
        assert select_coder_model_with_source(project, "task", cfg, "a", progress=lines.append) == ("b", "default")
    assert all("resting until" in line for line in lines)
    coder_rest.rest_after_failure("b", Exception("credits exhausted"))
    coder_rest.rest_after_failure("c", Exception("credits exhausted"))
    assert select_coder_model_with_source("one", "task", cfg, "a") == ("a", "default")
    assert select_coder_model_with_source("one", "task", cfg, "a", explicit_model="a") == ("a", "default")
    protocol = SimpleNamespace(initial_mode="work", get_mode=lambda mode: SimpleNamespace(coder_config={"model": "a"}))
    assert resolve_coder_model_with_source(None, protocol, None) == ("a", "pinned")
    assert resolve_coder_model_with_source("a", protocol, None) == ("a", "cli")


def test_jev_only_receives_available_models(monkeypatch, tmp_path):
    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    import snodo.model_selection_config as config
    import snodo_validator_tool_jev.selector as selector
    monkeypatch.setattr(config, "resolve_model_selection", lambda path: (SimpleNamespace(selector="jev", applied_to=["coder"], objective="quality"), None))
    seen = []
    def choose(candidates, *args, **kwargs):
        seen.extend(candidates)
        return SimpleNamespace(model="c", decided_by="jev", probability=None)
    monkeypatch.setattr(selector, "choose_model", choose)
    coder_rest.rest_after_failure("a", Exception("credits exhausted"))
    cfg = SimpleNamespace(fallback=["b", "c"], model_names=lambda: ["a", "b", "c"], model_notes=lambda: {})
    assert select_coder_model_with_source("project", "task", cfg, "a") == ("c", "jev")
    assert seen == ["b", "c"]


def test_takeover_records_only_allowance_and_success_clears(monkeypatch, tmp_path):
    from snodo.engine.nodes.coder_takeover import execute_with_takeover
    from snodo.coders.base import LLMCallError
    import snodo.engine.nodes.coder_takeover as takeover
    import snodo.infrastructure.config as config

    monkeypatch.setattr(coder_rest, "resolve_home", lambda: tmp_path)
    monkeypatch.setattr(config, "load_llm_config", lambda: SimpleNamespace(coder=SimpleNamespace(fallback=["b"])))
    monkeypatch.setattr(takeover, "respawn_coder", lambda builder, model: setattr(builder, "coder", SimpleNamespace(model=model)))
    monkeypatch.setattr("sys.argv", ["snodo"])
    reset_at = (coder_rest._now() + timedelta(days=2)).replace(microsecond=0)
    def run(task, token, coder, *args, **kwargs):
        if coder.model == "a":
            raise LLMCallError(f"The usage limit has been reached; resets at {reset_at.isoformat()}")
        return "done"
    builder = SimpleNamespace(coder=SimpleNamespace(model="a"), protocol=SimpleNamespace(get_mode=lambda mode: SimpleNamespace(coder_config={})),
        _coder_memory_summary=lambda state: "", executor_fn=run, workspace_mcp=None, git_mcp=None,
        _project_context_cache=None, _default_model="judge", _validator_runner=SimpleNamespace(_completion_fn=None), _progress=lambda line: None)
    state = SimpleNamespace(current_mode="work", task=None, validation_token=None)
    assert execute_with_takeover(builder, state) == "done"
    assert coder_rest.resting_models()["a"] == reset_at
    builder.coder.model = "a"
    builder.executor_fn = lambda *args, **kwargs: "done"
    assert execute_with_takeover(builder, state) == "done"
    assert coder_rest.resting_models() == {}
