"""CLI coverage for shared Jev recon selection and shadow scoring."""
from types import SimpleNamespace

import pytest

from snodo.cli.commands import recon_cmd


class Manager:
    submitted = []

    def __init__(self, root):
        pass

    def submit(self, query, paths, lanes, **kwargs):
        self.submitted.append([list(lane) for lane in lanes])
        return "recon-id"

    def shutdown(self, **kwargs):
        pass

    def get_status(self, recon_id):
        return {"results": [{"agent": "agent", "model": "chosen", "result": "done"}]}


@pytest.fixture
def cli_selection(monkeypatch, tmp_path):
    Manager.submitted = []
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: tmp_path)
    monkeypatch.setattr("snodo.config.ConfigManager.load", lambda self: {"llm": {"recon": {"models": ["openai/a", "openai/b"]}}})
    monkeypatch.setattr("snodo.config.ConfigManager.get_model_selection", lambda self: None)
    recon_module = SimpleNamespace(
        ReconManager=Manager, resolve_agent_model=lambda model: model,
        resolve_recon_agents_with_notice=lambda **kwargs: ([["openai/a", "openai/b"]], None),
    )
    monkeypatch.setitem(__import__("sys").modules, "snodo.recon", recon_module)
    monkeypatch.setattr("snodo.recon_settings.resolve_recon_settings", lambda config: {
        "max_tool_turns": 3, "max_tokens": 100, "deadline_seconds": 300,
    })
    policy = SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"], scorer="shadow")
    monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: SimpleNamespace(model_selection=policy))
    choice = SimpleNamespace(model="openai/b", probability=0.75, decided_by="jev")
    chooser_calls = []
    monkeypatch.setitem(__import__("sys").modules, "snodo_validator_tool_jev", SimpleNamespace())
    monkeypatch.setitem(__import__("sys").modules, "snodo_validator_tool_jev.selector", SimpleNamespace(
        choose_model=lambda candidates, objective, query, **kwargs: (chooser_calls.append((candidates, objective, query, kwargs)) or choice),
    ))
    history_calls, shadow_records = [], []
    monkeypatch.setattr("snodo.infrastructure.model_history.get_model_history", lambda *a, **kw: (history_calls.append(kw) or []))
    monkeypatch.setattr("snodo.infrastructure.model_scorer.score_models", lambda *a: SimpleNamespace(pick="openai/a", abstained=False, reason="ok"))
    monkeypatch.setattr("snodo.infrastructure.model_selection_shadow.append_record", lambda record, path: shadow_records.append(record))
    return tmp_path, chooser_calls, history_calls, shadow_records, recon_module


def _args(n=None, models=None):
    return SimpleNamespace(query="choose a model", paths=["."], num_agents=n, models=models, model_list=None)


def test_cli_selects_reorders_and_records_shadow(cli_selection, capsys):
    _, chooser, history, records, _ = cli_selection
    assert recon_cmd.recon_command(_args()) == 0
    assert chooser == [(["openai/a", "openai/b"], "balanced", "choose a model", {"descriptions": {}})]
    assert Manager.submitted[-1] == [["openai/b", "openai/a"]]
    assert len(records) == 1
    assert history == [{"activity": "recon", "models": ["openai/a", "openai/b"]}]
    output = capsys.readouterr().out
    assert "Jev chose openai/b" in output
    assert "Failover order for openai/b: openai/b → openai/a" in output


@pytest.mark.parametrize("case", ["no_selection", "not_applied", "multiple_agents", "explicit_agents", "single_model"])
def test_cli_skips_selection_and_shadow_when_ineligible(cli_selection, monkeypatch, case):
    from snodo.infrastructure import inflight_load

    _, chooser, history, records, recon_module = cli_selection
    counted = []
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", lambda *a, **kw: counted.append(a))
    if case == "no_selection":
        monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: SimpleNamespace(model_selection=None))
    elif case == "not_applied":
        policy = SimpleNamespace(selector="jev", objective="balanced", applied_to=["survey"], scorer="shadow")
        monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: SimpleNamespace(model_selection=policy))
    elif case == "multiple_agents":
        monkeypatch.setattr(recon_module, "resolve_recon_agents_with_notice", lambda **kwargs: ([["openai/a", "openai/b"], ["openai/c"]], None))
    elif case == "explicit_agents":
        from snodo.config import ConfigManager
        monkeypatch.setattr(ConfigManager, "provider_for_model", staticmethod(lambda model: "openai"))
        monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"openai": object()})
        monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: "key")
    elif case == "single_model":
        monkeypatch.setattr(recon_module, "resolve_recon_agents_with_notice", lambda **kwargs: ([["openai/a"]], None))
    assert recon_cmd.recon_command(_args(n=2 if case == "multiple_agents" else None, models=["openai/a"] if case == "explicit_agents" else None)) == 0
    assert not counted
    assert not chooser
    assert not history
    assert not records


def test_cli_uses_user_config_selection_and_records_shadow(cli_selection, monkeypatch):
    from snodo.config import ConfigManager

    _, chooser, history, records, _ = cli_selection
    monkeypatch.setattr(ConfigManager, "get_model_selection", lambda self: {
        "selector": "jev", "objective": "balanced", "applied_to": ["recon"], "scorer": "shadow",
    })
    monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: None)

    assert recon_cmd.recon_command(_args()) == 0
    assert chooser == [(["openai/a", "openai/b"], "balanced", "choose a model", {"descriptions": {}})]
    assert len(records) == 1
    assert history == [{"activity": "recon", "models": ["openai/a", "openai/b"]}]


def test_cli_protocol_block_overrides_user_config_as_a_whole(cli_selection, monkeypatch):
    from types import SimpleNamespace
    from snodo.config import ConfigManager

    _, chooser, history, records, _ = cli_selection
    monkeypatch.setattr(ConfigManager, "get_model_selection", lambda self: {
        "selector": "jev", "objective": "balanced", "applied_to": ["recon"], "scorer": "shadow",
    })
    monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: SimpleNamespace(
        model_selection=SimpleNamespace(selector="jev", objective="balanced", applied_to=["survey"], scorer="shadow")
    ))

    assert recon_cmd.recon_command(_args()) == 0
    assert not chooser
    assert not history
    assert not records


def test_cli_invalid_user_config_warns_and_keeps_configured_order(cli_selection, monkeypatch, capsys):
    from snodo.config import ConfigManager

    _, chooser, history, records, _ = cli_selection
    monkeypatch.setattr(ConfigManager, "get_model_selection", lambda self: {"selector": "unknown"})
    monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: None)

    assert recon_cmd.recon_command(_args()) == 0
    assert not chooser
    assert Manager.submitted[-1] == [["openai/a", "openai/b"]]
    assert not history
    assert not records
    warning = capsys.readouterr().err
    assert warning.count("Warning:") == 1
    assert "invalid model_selection in user config" in warning


def test_cli_passes_inflight_load_hint_to_chooser(cli_selection, monkeypatch):
    from snodo.config import ConfigManager
    from snodo.infrastructure import inflight_load

    _, chooser, history, records, _ = cli_selection
    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": [
        {"model": "openai/a", "note": "fast"}, {"model": "openai/b", "note": "steady"},
    ]}}})
    counted = []
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", lambda root, models, **kwargs: (
        counted.append((root, list(models))) or {"openai/a": 1, "openai/b": 4}
    ))

    assert recon_cmd.recon_command(_args()) == 0
    assert counted == [(
        cli_selection[0],
        ["openai/a", "openai/b"],
    )]
    assert chooser == [(["openai/a", "openai/b"], "balanced", "choose a model", {"descriptions": {
        "openai/a": "Now: 1 call in flight. fast",
        "openai/b": "Now: 4 calls in flight. steady",
    }})]
    assert Manager.submitted[-1] == [["openai/b", "openai/a"]]
    assert len(records) == 1
    assert history == [{"activity": "recon", "models": ["openai/a", "openai/b"]}]


@pytest.mark.parametrize("failure", ["none", "raises"])
def test_cli_counter_failure_keeps_todays_descriptions(failure, cli_selection, monkeypatch):
    from snodo.config import ConfigManager
    from snodo.infrastructure import inflight_load

    _, chooser, history, records, _ = cli_selection
    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": [
        {"model": "openai/a", "note": "fast"}, {"model": "openai/b", "note": "steady"},
    ]}}})
    if failure == "none":
        def counter(root, models, **kwargs):
            return None
    else:
        def counter(root, models, **kwargs):
            raise RuntimeError("boom")
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", counter)

    assert recon_cmd.recon_command(_args()) == 0
    assert chooser == [(["openai/a", "openai/b"], "balanced", "choose a model", {"descriptions": {
        "openai/a": "fast",
        "openai/b": "steady",
    }})]
    assert Manager.submitted[-1] == [["openai/b", "openai/a"]]
    assert len(records) == 1
    assert history == [{"activity": "recon", "models": ["openai/a", "openai/b"]}]


def test_cli_passes_user_config_selection_model(cli_selection, monkeypatch):
    from snodo.config import ConfigManager

    _, chooser, history, records, _ = cli_selection
    monkeypatch.setattr(ConfigManager, "get_model_selection", lambda self: {
        "selector": "jev", "objective": "balanced", "applied_to": ["recon"],
        "scorer": "shadow", "model": "ocgo/jev-1.16",
    })
    monkeypatch.setattr("snodo.model_selection_config.load_protocol", lambda path: None)

    assert recon_cmd.recon_command(_args()) == 0
    assert chooser == [(
        ["openai/a", "openai/b"], "balanced", "choose a model",
        {"descriptions": {}, "provider_model": "ocgo/jev-1.16"},
    )]
    assert len(records) == 1
