import json

from typer.testing import CliRunner

from snodo.cli.commands import models_shadow_report
from snodo.cli.commands.models_cmd import register
import typer


def _row(activity, jev, scorer, agreement, decided="jev"):
    return {"activity": activity, "jev_pick": jev, "scorer_pick": scorer,
            "jev_decided_by": decided, "agreement": agreement}


def test_shadow_report_outputs_counts_rate_and_model_table(tmp_path, monkeypatch, capsys):
    path = tmp_path / "shadow.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in [
        _row("recon", "m1", "m1", "agree"),
        _row("recon", "m1", "m2", "disagree"),
        _row("recon", "m3", "m3", "abstain"),
    ]))
    assert models_shadow_report.models_shadow_report_command("recon", path) == 0
    output = capsys.readouterr().out
    assert "3 decisions" in output
    assert "agree=1, disagree=1, abstain=1, no_jev=0" in output
    assert "Agreement rate: 50.0%" in output
    assert "m1" in output and "m2" in output


def test_shadow_report_missing_file_is_success(tmp_path, capsys):
    assert models_shadow_report.models_shadow_report_command("recon", tmp_path / "missing") == 0
    assert capsys.readouterr().out == "No model selection shadow records found.\n"


def test_shadow_report_unknown_activity_is_error(tmp_path, capsys):
    path = tmp_path / "shadow.jsonl"
    path.write_text(json.dumps(_row("other", "m", "m", "agree")))
    assert models_shadow_report.models_shadow_report_command("recon", path) == 1
    assert "unknown activity 'recon'" in capsys.readouterr().err


def test_models_help_includes_shadow_report():
    app = typer.Typer()
    register(app)
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "shadow-report" in result.output
