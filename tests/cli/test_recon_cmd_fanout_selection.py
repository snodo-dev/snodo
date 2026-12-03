"""CLI coverage for Jev-ranked recon fan-out dispatch."""
from types import SimpleNamespace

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


def _setup(monkeypatch, tmp_path, resolver=None):
    Manager.submitted = []
    pool = ["openai/a", "openai/b", "openai/c"]
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: tmp_path)
    monkeypatch.setattr("snodo.config.ConfigManager.load", lambda self: {"llm": {"recon": {"models": pool}}})
    recon_module = SimpleNamespace(
        ReconManager=Manager,
        resolve_recon_agents_with_notice=resolver or (lambda **kwargs: ([[model] for model in pool[:kwargs["requested_n"] or 2]], None)),
        resolve_agent_model=lambda model: model,
    )
    monkeypatch.setitem(__import__("sys").modules, "snodo.recon", recon_module)
    monkeypatch.setattr("snodo.recon_settings.resolve_recon_settings", lambda config: {
        "max_tool_turns": 3, "max_tokens": 100, "deadline_seconds": 300,
    })
    monkeypatch.setattr(recon_cmd, "_recon_budget_line", lambda *args: "budget")
    monkeypatch.setattr("snodo.cli.commands.recon_cmd.record_recon_shadow", lambda *args: None, raising=False)
    return pool


def _args(n=2, models=None):
    return SimpleNamespace(query="inspect", paths=["."], num_agents=n, models=models, model_list=None)


def test_ranked_fanout_passes_pool_and_reports_lanes(monkeypatch, tmp_path, capsys):
    pool = _setup(monkeypatch, tmp_path)
    calls = []

    def select(root, query, lanes, *, explicit_agents, recon_pool):
        calls.append((explicit_agents, recon_pool))
        lanes[:] = [["openai/c"], ["openai/a"]]
        return {"selection": object(), "choice": SimpleNamespace(model="openai/c", probability=0.9, decided_by="jev"),
                "fanout_ranked": True, "chosen_models": ["openai/c", "openai/a"]}

    monkeypatch.setattr("snodo.recon_model_selection.select_recon_model", select, raising=False)
    monkeypatch.setattr("snodo.recon_model_selection.record_recon_shadow", lambda *args: None)
    assert recon_cmd.recon_command(_args()) == 0
    captured = capsys.readouterr()
    output = captured.out
    assert "uses the first" not in captured.err
    assert calls == [(False, pool)]
    assert "Jev chose openai/c, openai/a (ranked for fan-out)." in output
    assert "Agents: openai/c, openai/a" in output
    assert Manager.submitted[-1] == [["openai/c"], ["openai/a"]]


def test_unranked_run_output_unchanged(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("snodo.recon_model_selection.select_recon_model", lambda *a, **kw: {"selection": None, "choice": None})
    monkeypatch.setattr("snodo.recon_model_selection.record_recon_shadow", lambda *args: None)
    assert recon_cmd.recon_command(_args()) == 0
    captured = capsys.readouterr()
    output = captured.out
    assert captured.err.count("uses the first") == 1
    assert "Jev chose" not in output
    assert "Jev default used" not in output
    assert "Agents: openai/a, openai/b" in output


def test_explicit_models_mark_selection_bypassed(monkeypatch, tmp_path, capsys):
    pool = _setup(monkeypatch, tmp_path)
    from snodo.config import ConfigManager
    monkeypatch.setattr(ConfigManager, "provider_for_model", staticmethod(lambda model: "openai"))
    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"openai": object()})
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: "key")
    calls = []
    monkeypatch.setattr("snodo.recon_model_selection.select_recon_model", lambda *a, **kw: (calls.append(kw) or {"selection": None, "choice": None}))
    monkeypatch.setattr("snodo.recon_model_selection.record_recon_shadow", lambda *args: None)
    assert recon_cmd.recon_command(_args(n=None, models=["openai/x"])) == 0
    assert calls == [{"explicit_agents": True, "recon_pool": pool}]
    assert "Agents: openai/x" in capsys.readouterr().out


def test_default_selection_reports_existing_default_line(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr("snodo.recon_model_selection.select_recon_model", lambda *a, **kw: {
        "selection": object(), "choice": SimpleNamespace(model="openai/a", probability=0.0, decided_by="default"),
    })
    monkeypatch.setattr("snodo.recon_model_selection.record_recon_shadow", lambda *args: None)
    assert recon_cmd.recon_command(_args()) == 0
    output = capsys.readouterr().out
    assert "Jev default used; configured model order retained." in output
    assert "Agents: openai/a, openai/b" in output
