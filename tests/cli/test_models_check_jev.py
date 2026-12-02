from types import SimpleNamespace
import sys

from snodo.cli.commands import models_check


def _enable_jev(monkeypatch, chooser):
    selection = SimpleNamespace(selector="jev", objective="quality", applied_to=["recon", "coder"])
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.protocols.load_protocol", lambda path: SimpleNamespace(model_selection=selection))
    package = type(sys)("snodo_validator_tool_jev")
    package.__path__ = []
    selector = type(sys)("snodo_validator_tool_jev.selector")
    selector.choose_model = chooser
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", package)
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", selector)


def test_models_check_reports_jev_after_models(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="jev", reason=""))
    result = models_check.check_configured_models(
        lambda: [("coder", "openai/gpt-4o")], lambda *a, **k: None,
    )
    output = capsys.readouterr().out
    assert result == 0
    assert output.index("OK") < output.index("Jev")
    assert "OK       Jev (recon, coder)" in output


def test_models_check_jev_fallback_fails_without_leaking_key(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="default", reason="key unavailable"))
    monkeypatch.setattr("snodo.cli.commands.models_check._check_jev_selection", models_check._check_jev_selection)
    # The chooser reason, not provider credentials, is the only diagnostic displayed.
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 1
    assert "FAILED   Jev (recon, coder): key unavailable" in output
    assert "secret" not in output


def test_models_check_jev_missing_package_is_not_checkable(monkeypatch, capsys):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    selection = SimpleNamespace(selector="jev", objective="quality", applied_to=["recon"])
    monkeypatch.setattr("snodo.protocols.load_protocol", lambda path: SimpleNamespace(model_selection=selection))
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", None)
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", None)
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    assert result == 0
    assert "NOT CHECKABLE Jev (recon)" in capsys.readouterr().out


def test_models_check_without_model_selection_adds_nothing(monkeypatch, capsys):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.protocols.load_protocol", lambda path: SimpleNamespace(model_selection=None))
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    assert result == 0
    assert capsys.readouterr().out == "No models configured.\n"
