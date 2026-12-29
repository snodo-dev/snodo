from types import SimpleNamespace
import sys

import pytest

from snodo.cli.commands.models_check import (
    JevModelCheckResult,
    ModelCheckResult,
    collect_model_check_results,
)


def _disable_jev(monkeypatch):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda root: (None, None),
    )


def _isolate_models(monkeypatch):
    from snodo.config import ConfigManager

    _disable_jev(monkeypatch)
    monkeypatch.setattr(
        ConfigManager,
        "_provider_for_model",
        staticmethod(lambda model: model.split("/", 1)[0]),
    )
    monkeypatch.setattr(ConfigManager, "provider_uses_oauth", lambda self, provider: False)
    monkeypatch.setattr(
        ConfigManager,
        "resolve_litellm_model",
        staticmethod(lambda model: model),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)


def test_collect_model_check_results_reports_answer_failure_and_uncheckable(
    monkeypatch, capsys,
):
    _isolate_models(monkeypatch)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    calls = []

    def canary(model, role):
        calls.append((model, role))
        if model == "anthropic/bad":
            raise RuntimeError("provider rejected request")

    results = collect_model_check_results(
        lambda: [
            ("coder", "openai/good"),
            ("validator", "anthropic/bad"),
            ("coder", "codex-cli/model"),
        ],
        canary,
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""

    model_results = [result for result in results if not isinstance(result, JevModelCheckResult)]
    assert all(isinstance(result, ModelCheckResult) for result in model_results)
    assert [(result.role, result.model, result.name, result.answered) for result in model_results] == [
        ("coder", "openai/good", "openai/good", True),
        ("validator", "anthropic/bad", "anthropic/bad", False),
        ("coder", "codex-cli/model", "codex-cli/model", None),
    ]
    assert model_results[0].reason == ""
    assert "provider rejected request" in model_results[1].reason
    assert "subprocess" in model_results[2].reason
    assert calls == [("openai/good", "coder"), ("anthropic/bad", "validator")]

    jev_result = results[-1]
    assert isinstance(jev_result, JevModelCheckResult)
    assert (jev_result.role, jev_result.model, jev_result.answered) == (
        "jev", "Jev model selector", None,
    )
    assert "Jev is not enabled" in jev_result.reason
    assert jev_result.activities == ()


def test_collect_model_check_results_redacts_keys_from_failure_reason(
    monkeypatch, capsys,
):
    from snodo.config import ConfigManager

    _isolate_models(monkeypatch)
    monkeypatch.setattr(
        ConfigManager, "get_key_for_model", lambda self, model: "plain-secret-value",
    )

    def canary(model, role):
        raise RuntimeError("auth failed for plain-secret-value and sk-abcdefgh12345678")

    results = collect_model_check_results(
        lambda: [("coder", "openai/bad")], canary,
    )

    model_result = next(result for result in results if not isinstance(result, JevModelCheckResult))
    assert model_result.answered is False
    assert "plain-secret-value" not in model_result.reason
    assert "sk-abcdefgh12345678" not in model_result.reason
    assert "[redacted]" in model_result.reason
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_collect_model_check_results_includes_jev_selection_result(monkeypatch, capsys):
    selection = SimpleNamespace(
        selector="jev", objective="quality", applied_to=["recon", "coder"],
    )
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda root: (selection, None),
    )
    package = type(sys)("snodo_validator_tool_jev")
    package.__path__ = []
    selector = type(sys)("snodo_validator_tool_jev.selector")
    selector.choose_model = lambda *args: SimpleNamespace(decided_by="jev", reason="")
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", package)
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", selector)

    results = collect_model_check_results(lambda: [], lambda *a, **k: pytest.fail())

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert len(results) == 1
    jev_result = results[0]
    assert isinstance(jev_result, JevModelCheckResult)
    assert (jev_result.role, jev_result.model, jev_result.answered) == (
        "jev", "Jev model selector", True,
    )
    assert jev_result.reason == ""
    assert jev_result.activities == ("recon", "coder")
