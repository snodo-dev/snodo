"""Probability-ranked Jev selection for recon fan-out lanes."""
import sys
from types import ModuleType, SimpleNamespace

import pytest

from snodo.recon_model_selection import select_recon_model


@pytest.fixture
def jev(monkeypatch):
    selection = SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"])
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda root: (selection, None),
    )
    module = ModuleType("snodo_validator_tool_jev.selector")
    calls = []

    def choose(candidates, objective, query, **kwargs):
        calls.append((list(candidates), kwargs.get("descriptions")))
        return SimpleNamespace(
            model=candidates[0], decided_by="jev", probability=0.8,
            probabilities={"openai/a": 0.1, "openai/b": 0.7, "openai/c": 0.4,
                           "openai/d": 0.9, "openai/e": 0.2},
        )

    module.choose_model = choose
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", ModuleType("snodo_validator_tool_jev"))
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", module)
    return calls


def test_fanout_uses_top_probability_pool(jev, tmp_path):
    lanes = [["openai/a"], ["openai/b"], ["openai/c"]]
    pool = ["openai/a", "openai/b", "openai/c", "openai/d", "openai/e", "luna/local"]

    result = select_recon_model(tmp_path, "query", lanes, recon_pool=pool)

    assert jev[0][0] == ["openai/a", "openai/b", "openai/c", "openai/d", "openai/e"]
    assert lanes == [["openai/d"], ["openai/b"], ["openai/c"]]
    assert result["fanout_ranked"] is True
    assert result["chosen_models"] == ["openai/d", "openai/b", "openai/c"]


def test_pool_not_larger_than_fanout_is_still_consulted(jev, tmp_path):
    lanes = [["openai/a"], ["openai/b"]]
    pool = ["openai/a", "openai/b"]

    result = select_recon_model(tmp_path, "query", lanes, recon_pool=pool)

    assert len(jev) == 1
    assert result["fanout_ranked"] is True
    assert lanes == [["openai/b"], ["openai/a"]]
    assert result["chosen_models"] == ["openai/b", "openai/a"]


def test_explicit_fanout_is_untouched(jev, tmp_path):
    lanes = [["openai/a"], ["openai/b"]]
    original = [lane[:] for lane in lanes]
    select_recon_model(tmp_path, "query", lanes, explicit_agents=True, recon_pool=["a", "b", "c"])
    assert lanes == original
    assert jev == []


@pytest.mark.parametrize("ranking", [None, "missing"])
def test_failed_ranking_preserves_lanes_with_one_warning(jev, monkeypatch, tmp_path, capsys, ranking):
    if ranking == "missing":
        jev.clear()
        sys.modules["snodo_validator_tool_jev.selector"].choose_model = lambda *args, **kwargs: SimpleNamespace(
            model="openai/a", decided_by="jev", probability=0.8, probabilities=None
        )
    lanes = [["openai/a"], ["openai/b"]]
    original = [lane[:] for lane in lanes]
    if ranking is None:
        del sys.modules["snodo_validator_tool_jev.selector"]
    select_recon_model(tmp_path, "query", lanes, recon_pool=["openai/a", "openai/b", "openai/c"])
    assert lanes == original
    assert capsys.readouterr().err.count("Warning:") == 1


def test_duplicate_provider_models_are_deduplicated_in_rank_order(jev, monkeypatch, tmp_path):
    probabilities = {
        "ocgo2/deepseek-v4.1-flash": 0.95,
        "bailian/deepseek-v4.1-flash": 0.85,
        "ocgo/qwen3.8-flash": 0.75,
        "openai/gpt-6.2": 0.65,
    }
    def choose(candidates, objective, query, **kwargs):
        jev.append((list(candidates), kwargs.get("descriptions")))
        return SimpleNamespace(
            model="ocgo2/deepseek-v4.1-flash", decided_by="jev", probability=0.95,
            probabilities=probabilities,
        )

    sys.modules["snodo_validator_tool_jev.selector"].choose_model = choose
    lanes = [["old/a"], ["old/b"], ["old/c"]]

    result = select_recon_model(
        tmp_path, "query", lanes,
        recon_pool=list(probabilities),
    )

    assert lanes == [["ocgo2/deepseek-v4.1-flash"], ["ocgo/qwen3.8-flash"], ["openai/gpt-6.2"]]
    assert result["chosen_models"] == [lane[0] for lane in lanes]
    assert len(jev) == 1


def test_fewer_distinct_ranked_models_shrinks_fanout_and_warns_once(
    jev, monkeypatch, tmp_path, capsys,
):
    probabilities = {
        "provider-a/shared": 0.9,
        "provider-b/shared": 0.8,
        "provider-c/other": 0.7,
    }
    def choose(candidates, objective, query, **kwargs):
        jev.append((list(candidates), kwargs.get("descriptions")))
        return SimpleNamespace(
            model="provider-a/shared", decided_by="jev", probability=0.9,
            probabilities=probabilities,
        )

    sys.modules["snodo_validator_tool_jev.selector"].choose_model = choose
    lanes = [["old/a"], ["old/b"], ["old/c"]]

    result = select_recon_model(tmp_path, "query", lanes, recon_pool=list(probabilities))

    assert lanes == [["provider-a/shared"], ["provider-c/other"]]
    assert result["chosen_models"] == ["provider-a/shared", "provider-c/other"]
    assert capsys.readouterr().err.count("Warning:") == 1
    assert len(jev) == 1
