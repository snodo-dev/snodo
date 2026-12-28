from types import SimpleNamespace
import sys

from snodo.cli.commands import models_check


def _selection(selector="jev", activities=None, model=None):
    selection = SimpleNamespace(
        selector=selector, objective="quality", applied_to=activities or ["recon", "coder"],
    )
    if model is not None:
        selection.model = model
    return selection


def _enable_jev(monkeypatch, chooser, activities=None, model=None):
    selection = _selection(activities=activities, model=model)
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (selection, None))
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
    assert "OK       Jev model selector (recon, coder)" in output


def test_models_check_jev_fallback_fails_without_leaking_key(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="default", reason="key unavailable"))
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 1
    assert "FAILED   Jev model selector (recon, coder): key unavailable" in output
    assert "secret" not in output


def test_models_check_jev_missing_package_is_not_checkable(monkeypatch, capsys):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (_selection(activities=["recon"]), None))
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev", None)
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", None)
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 0
    assert "NOT CHECKABLE Jev model selector (recon): Install the optional Jev package" in output


def test_models_check_without_selection_reports_not_enabled(monkeypatch, capsys):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (None, None))
    result = models_check.check_configured_models(lambda: [("coder", "openai/gpt-4o")], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 0
    assert "NOT CHECKABLE Jev model selector (no activities): Jev is not enabled" in output


def test_models_check_invalid_user_selection_is_not_checkable(monkeypatch, capsys):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (None, "invalid selector"))
    result = models_check.check_configured_models(lambda: [("coder", "openai/gpt-4o")], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 0
    assert "NOT CHECKABLE Jev model selector (no activities): model_selection in user config is invalid: invalid selector" in output


def test_models_check_without_model_selection_adds_nothing(monkeypatch, capsys):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: "/project")
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (None, None))
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    assert result == 0
    assert capsys.readouterr().out == "No models configured.\n"


def _stub_coder_candidates(monkeypatch, names):
    monkeypatch.setattr(
        "snodo.infrastructure.config.load_llm_config",
        lambda: SimpleNamespace(coder=SimpleNamespace(model_names=lambda: names)),
    )


def test_models_check_coder_candidates_report_selection_run(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="jev", reason=""))
    _stub_coder_candidates(monkeypatch, ["openai/gpt-4o", "anthropic/claude", "openai/gpt-4o"])
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 0
    assert "coder candidates: openai/gpt-4o, anthropic/claude" in output
    assert "coder selection will run" in output


def test_models_check_single_coder_candidate_skips_selection(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="jev", reason=""))
    _stub_coder_candidates(monkeypatch, ["openai/gpt-4o"])
    models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert "coder candidates: openai/gpt-4o" in output
    assert "coder selection will be skipped" in output


def test_models_check_coder_not_applied_output_is_unchanged(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="jev", reason=""), ["recon"])
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    assert result == 0
    assert capsys.readouterr().out == (
        "Configured model check:\n"
        "  OK       Jev model selector (recon)\n"
    )


def test_models_check_reports_named_provider_and_model(monkeypatch, capsys):
    seen = []
    _enable_jev(
        monkeypatch,
        lambda *args, **kwargs: (
            seen.append(kwargs) or SimpleNamespace(decided_by="jev", reason="")
        ),
        model="ocgo/jev-1.16",
    )
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 0
    assert "ocgo" in output and "jev-1.16" in output
    assert seen[0]["provider_model"] == "ocgo/jev-1.16"


def test_models_check_named_provider_failure_reports_reason(monkeypatch, capsys):
    seen = []
    _enable_jev(
        monkeypatch,
        lambda *args, **kwargs: (
            seen.append(kwargs) or SimpleNamespace(
                decided_by="default", reason="Provider 'ocgo' has no API key",
            )
        ),
        model="ocgo/jev-1.16",
    )
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 1
    assert "FAILED   Jev model selector" in output
    assert "Provider 'ocgo' has no API key" in output
    assert seen[0]["provider_model"] == "ocgo/jev-1.16"


def test_models_check_without_selection_model_omits_keyword(monkeypatch, capsys):
    seen = []
    _enable_jev(
        monkeypatch,
        lambda *args, **kwargs: (
            seen.append(kwargs) or SimpleNamespace(decided_by="jev", reason="")
        ),
    )
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    capsys.readouterr()
    assert result == 0
    assert seen == [{}]


def test_models_check_jev_connectivity_runs_once_for_multiple_activities(monkeypatch, capsys):
    calls = []
    _enable_jev(
        monkeypatch,
        lambda *args: (calls.append(args) or SimpleNamespace(decided_by="jev", reason="")),
        ["recon", "validators", "coder"],
    )
    _stub_coder_candidates(monkeypatch, ["one", "two"])
    models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    capsys.readouterr()
    assert len(calls) == 1


def test_models_check_unreadable_coder_config_is_nonfatal(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="jev", reason=""))
    monkeypatch.setattr(
        "snodo.infrastructure.config.load_llm_config",
        lambda: (_ for _ in ()).throw(OSError("unreadable")),
    )
    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    assert result == 0
    assert "coder candidates: none" in capsys.readouterr().out


def test_models_check_lists_candidates_without_notes(monkeypatch, capsys):
    _enable_jev(monkeypatch, lambda *args: SimpleNamespace(decided_by="jev", reason=""), ["validators", "coder", "recon"])

    class Candidates:
        def __init__(self, models):
            self.models = models

        def model_names(self):
            return [name for name, _note in self.models]

        def model_notes(self):
            return {name: note for name, note in self.models if note}

    config = SimpleNamespace(
        validator=Candidates([("validator/no-note", None), ("validator/noted", "careful reviewer")]),
        coder=Candidates([("coder/no-note", None), ("coder/noted", "fast coder")]),
        recon=Candidates([("recon/no-note", None), ("recon/noted", "strong search")]),
    )
    monkeypatch.setattr("snodo.infrastructure.config.load_llm_config", lambda: config)

    result = models_check.check_configured_models(lambda: [], lambda *a, **k: None)
    output = capsys.readouterr().out
    assert result == 0
    note_lines = [line for line in output.splitlines() if "candidates without notes:" in line]
    assert any("validators candidates without notes: validator/no-note" in line for line in note_lines)
    assert any("coder candidates without notes: coder/no-note" in line for line in note_lines)
    assert any("recon candidates without notes: recon/no-note" in line for line in note_lines)
    for activity, noted_model in (
        ("validators", "validator/noted"),
        ("coder", "coder/noted"),
        ("recon", "recon/noted"),
    ):
        line = next(line for line in note_lines if f"{activity} candidates without notes:" in line)
        listed = line.split(f"{activity} candidates without notes: ", 1)[1].split(";", 1)[0]
        assert noted_model not in listed
