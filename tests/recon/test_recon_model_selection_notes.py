"""Jev recon candidate descriptions come from notes or the model catalog."""
import sys
from types import ModuleType, SimpleNamespace

import pytest

from snodo.recon_model_selection import select_recon_model


@pytest.mark.parametrize(
    ("models", "catalog", "expected"),
    [
        ([{"model": "openai/a", "note": "preferred"}, "openai/b"], lambda model: f"catalog:{model}", {"openai/a": "preferred", "openai/b": "catalog:openai/b"}),
        (["openai/a", "openai/b"], lambda model: f"catalog:{model}", {"openai/a": "catalog:openai/a", "openai/b": "catalog:openai/b"}),
        (["openai/a", "openai/b"], lambda model: (_ for _ in ()).throw(RuntimeError()) if model == "openai/a" else "catalog:b", {"openai/b": "catalog:b"}),
    ],
)
def test_recon_descriptions(models, catalog, expected, monkeypatch, tmp_path):
    from snodo.config import ConfigManager
    from snodo.infrastructure import model_catalog

    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": models}}})
    monkeypatch.setattr(model_catalog, "describe", catalog, raising=False)
    selection = SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"])
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (selection, None))
    choice = SimpleNamespace(model="openai/b", decided_by="jev")
    calls = []
    chooser = ModuleType("snodo_validator_tool_jev.selector")
    chooser.choose_model = lambda candidates, objective, query, **kwargs: (calls.append((candidates, kwargs["descriptions"])) or choice)
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", ModuleType("snodo_validator_tool_jev"))
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", chooser)

    lanes = [["openai/a", "openai/b"]]
    result = select_recon_model(tmp_path, "query", lanes)

    assert calls == [(["openai/a", "openai/b"], expected)]
    assert lanes == [["openai/b", "openai/a"]]
    assert result["candidates"] == ["openai/a", "openai/b"]


def _chooser(monkeypatch, choice):
    calls = []
    chooser = ModuleType("snodo_validator_tool_jev.selector")
    chooser.choose_model = lambda candidates, objective, query, **kwargs: (calls.append((candidates, kwargs["descriptions"])) or choice)
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", ModuleType("snodo_validator_tool_jev"))
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", chooser)
    return calls


def test_recon_descriptions_lead_with_inflight_load_and_keep_notes(monkeypatch, tmp_path):
    from snodo.config import ConfigManager
    from snodo.infrastructure import inflight_load

    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": [
        {"model": "openai/a", "note": "preferred"},
        {"model": "openai/b", "note": "second"},
    ]}}})
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (
        SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"]), None,
    ))
    counted = []
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", lambda root, models, **kwargs: (
        counted.append((root, list(models))) or {"openai/a": 2, "openai/b": 0}
    ))
    calls = _chooser(monkeypatch, SimpleNamespace(model="openai/b", decided_by="jev"))

    lanes = [["openai/a", "openai/b"]]
    result = select_recon_model(tmp_path, "query", lanes)

    assert calls == [(["openai/a", "openai/b"], {
        "openai/a": "Now: 2 calls in flight. preferred",
        "openai/b": "Now: no calls in flight. second",
    })]
    assert counted == [(tmp_path, ["openai/a", "openai/b"])]
    assert result["candidates"] == ["openai/a", "openai/b"]
    assert lanes == [["openai/b", "openai/a"]]


@pytest.mark.parametrize("failure", ["none", "raises"])
def test_recon_descriptions_unchanged_when_count_unavailable_or_fails(failure, monkeypatch, tmp_path):
    from snodo.config import ConfigManager
    from snodo.infrastructure import inflight_load, model_catalog

    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": [
        {"model": "openai/a", "note": "preferred"}, "openai/b",
    ]}}})
    monkeypatch.setattr(model_catalog, "describe", lambda model: f"catalog:{model}", raising=False)
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (
        SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"]), None,
    ))
    if failure == "none":
        def counter(root, models, **kwargs):
            return None
    else:
        def counter(root, models, **kwargs):
            raise RuntimeError("boom")
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", counter)
    calls = _chooser(monkeypatch, SimpleNamespace(model="openai/b", decided_by="jev"))

    lanes = [["openai/a", "openai/b"]]
    result = select_recon_model(tmp_path, "query", lanes)

    assert calls == [(["openai/a", "openai/b"], {
        "openai/a": "preferred",
        "openai/b": "catalog:openai/b",
    })]
    assert result["candidates"] == ["openai/a", "openai/b"]
    assert lanes == [["openai/b", "openai/a"]]


def test_recon_candidate_with_load_and_no_description_gets_sentence_alone(monkeypatch, tmp_path):
    from snodo.config import ConfigManager
    from snodo.infrastructure import inflight_load, model_catalog

    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": ["openai/a"]}}})
    monkeypatch.setattr(model_catalog, "describe", lambda model: None, raising=False)
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (
        SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"]), None,
    ))
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", lambda root, models, **kwargs: {
        "openai/a": 1, "openai/b": 3,
    })
    calls = _chooser(monkeypatch, SimpleNamespace(model="openai/b", decided_by="jev"))

    lanes = [["openai/a", "openai/b"]]
    result = select_recon_model(tmp_path, "query", lanes)

    assert calls == [(["openai/a", "openai/b"], {
        "openai/a": "Now: 1 call in flight.",
        "openai/b": "Now: 3 calls in flight.",
    })]
    assert result["candidates"] == ["openai/a", "openai/b"]


def test_recon_load_hint_does_not_exclude_candidates_on_custom_recon_pool(monkeypatch, tmp_path):
    from snodo.config import ConfigManager
    from snodo.infrastructure import inflight_load

    monkeypatch.setattr(ConfigManager, "load", lambda self: {"llm": {"recon": {"models": []}}})
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (
        SimpleNamespace(selector="jev", objective="balanced", applied_to=["recon"]), None,
    ))
    monkeypatch.setattr(inflight_load, "count_inflight_by_model", lambda root, models, **kwargs: {
        "openai/a": 5, "openai/b": 0,
    })
    calls = _chooser(monkeypatch, SimpleNamespace(model="openai/a", decided_by="jev"))

    lanes = [["openai/a", "openai/b"]]
    result = select_recon_model(tmp_path, "query", lanes, recon_pool=["openai/a", "openai/b", "openai/luna"])

    assert calls == [(["openai/a", "openai/b"], {
        "openai/a": "Now: 5 calls in flight.",
        "openai/b": "Now: no calls in flight.",
    })]
    assert result["candidates"] == ["openai/a", "openai/b"]
