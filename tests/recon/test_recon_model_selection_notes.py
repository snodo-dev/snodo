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
