from unittest.mock import patch

from snodo.mcp.recon_handlers import ReconToolHandler


def test_handle_recon_passes_pool_and_returns_ranked_fanout():
    ranked_lanes = [["m3"], ["m1"]]

    def choose(_root, _query, lanes, *, explicit_agents, recon_pool):
        assert explicit_agents is False
        assert recon_pool == ["m1", "m2", "m3"]
        lanes[:] = ranked_lanes
        return {}

    with patch("snodo.config.ConfigManager.load", return_value={"llm": {"recon": {"models": ["m1", "m2", "m3"], "num_agents": 3}}}), \
         patch("snodo.recon.resolve_recon_agents_with_notice", return_value=([["m1"], ["m2"], ["m3"]], None)), \
         patch("snodo.recon_model_selection.select_recon_model", side_effect=choose), \
         patch("snodo.recon.ReconManager") as manager:
        manager.return_value.submit.return_value = "recon-id"
        result = ReconToolHandler("/tmp/project").handle_recon({"query": "q"})

    assert result["agents"] == ["m3", "m1"]
    assert result["agent_count"] == 2


def test_handle_recon_defers_unused_warning_until_selection(capsys):
    ranked_lanes = [["m3"], ["m1"]]

    def choose(_root, _query, lanes, *, explicit_agents, recon_pool):
        lanes[:] = ranked_lanes
        return {"fanout_ranked": True}

    with patch("snodo.config.ConfigManager.load", return_value={"llm": {"recon": {"models": ["m1", "m2", "m3"], "num_agents": 2}}}), \
         patch("snodo.recon.resolve_recon_agents_with_notice", return_value=([["m1"], ["m2"]], None)), \
         patch("snodo.recon_model_selection.select_recon_model", side_effect=choose), \
         patch("snodo.recon.ReconManager") as manager:
        manager.return_value.submit.return_value = "recon-id"
        ReconToolHandler("/tmp/project").handle_recon({"query": "q"})

    assert "uses the first" not in capsys.readouterr().err


def test_handle_recon_warns_once_when_selection_does_not_rank(capsys):
    with patch("snodo.config.ConfigManager.load", return_value={"llm": {"recon": {"models": ["m1", "m2", "m3"], "num_agents": 2}}}), \
         patch("snodo.recon.resolve_recon_agents_with_notice", return_value=([["m1"], ["m2"]], None)), \
         patch("snodo.recon_model_selection.select_recon_model", return_value={}), \
         patch("snodo.recon.ReconManager") as manager:
        manager.return_value.submit.return_value = "recon-id"
        ReconToolHandler("/tmp/project").handle_recon({"query": "q"})

    assert capsys.readouterr().err.count("uses the first") == 1
