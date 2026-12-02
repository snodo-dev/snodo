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
        {**_row("recon", "m3", "m3", "abstain"), "scorer_abstained": True, "scorer_reason": "insufficient data"},
    ]))
    assert models_shadow_report.models_shadow_report_command("recon", path) == 0
    output = capsys.readouterr().out
    assert "3 decisions" in output
    assert "Agreement outcomes" in output
    assert "agree" in output and "disagree" in output
    assert "Agreement rate: 50.0%" in output
    assert "m1" in output and "m2" in output
    assert "Scorer abstain reasons" in output
    assert "insufficient data" in output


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


def test_shadow_report_json_payload(tmp_path, capsys):
    path = tmp_path / "shadow.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in [
        _row("recon", "z-model", "z-model", "agree"),
        _row("recon", "a-model", "b-model", "disagree"),
    ]))
    assert models_shadow_report.models_shadow_report_command("recon", path, True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == "snodo.models.shadow-report.v1"
    assert payload["ok"] is True
    assert set(payload) == {"schema", "ok", "activity", "decisions", "agreement_counts", "agreement_rate", "abstain_reasons", "models"}
    assert payload["agreement_rate"] == 0.5
    assert [row["model"] for row in payload["models"]] == ["a-model", "b-model", "z-model"]


def test_shadow_report_json_empty_and_unknown_activity(tmp_path, capsys):
    path = tmp_path / "missing.jsonl"
    assert models_shadow_report.models_shadow_report_command("recon", path, True) == 0
    empty = json.loads(capsys.readouterr().out)
    assert empty["decisions"] == 0 and empty["agreement_rate"] is None
    assert empty["models"] == [] and empty["abstain_reasons"] == {}
    path.write_text(json.dumps(_row("other", "m", "m", "agree")))
    assert models_shadow_report.models_shadow_report_command("recon", path, True) == 1
    error = json.loads(capsys.readouterr().out)
    assert error["schema"] == "snodo.models.shadow-report.v1"
    assert error["ok"] is False and "unknown activity 'recon'" in error["error"]


def test_shadow_report_long_model_name_is_aligned(tmp_path, capsys):
    model = "provider/a-model-name-that-is-longer-than-twenty-one-characters"
    path = tmp_path / "shadow.jsonl"
    path.write_text(json.dumps(_row("recon", model, model, "agree")))
    assert models_shadow_report.models_shadow_report_command("recon", path) == 0
    output = capsys.readouterr().out
    assert "provider/" in output and "twenty-one-characters" in output and "Model picks" in output
    lines = output.splitlines()
    model_header = next(line for line in lines if "Model" in line and "Jev picks" in line)
    model_row = next(line for line in lines if model in line)
    assert model_header.index("Model") == model_row.index(model)


def test_shadow_report_omits_abstain_reasons_without_abstentions(tmp_path, capsys):
    path = tmp_path / "shadow.jsonl"
    path.write_text(json.dumps(_row("recon", "m1", "m1", "agree")))

    assert models_shadow_report.models_shadow_report_command("recon", path) == 0

    output = capsys.readouterr().out
    assert "Model picks" in output
    assert "Scorer abstain reasons" not in output
