import json

import typer
from typer.testing import CliRunner

from snodo.cli.commands import models_cmd
from snodo.cli.commands.models_cmd import register


def _record(role="validator:adr", provider="openai", model="gpt-test", timestamp=1_800_000_000):
    return {
        "timestamp": timestamp, "role": role, "job_id": "job-1", "task_id": "task-1",
        "provider": provider, "served_model": model, "input_tokens": 100,
        "output_tokens": 20, "cache_read_tokens": 50, "duration_ms": 1000,
    }


def _project(tmp_path, usage):
    record = tmp_path / ".snodo" / "jobs" / "job-1" / "state.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"usage": usage}))


def _runner():
    app = typer.Typer()
    register(app)
    return CliRunner(), app


def test_usage_stats_table_json_and_arguments(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(models_cmd, "resolve_project_root", lambda: tmp_path)
    _project(tmp_path, [_record(), _record(provider="anthropic", model="claude-test", timestamp=1_800_000_001)])
    runner, app = _runner()

    table = runner.invoke(app, ["models", "--usage-stats", "--days", "7", "--role", "validator:adr"])
    assert table.exit_code == 0
    assert "openai/gpt-test" in table.stdout
    assert "anthropic/claude-test" in table.stdout
    assert "Calls" in table.stdout

    result = runner.invoke(app, ["models", "--usage-stats", "--days", "7", "--role", "validator:adr", "--json"])
    assert result.exit_code == 0
    document = json.loads(result.stdout)
    assert document["schema"] == "snodo.models-usage-stats.v1"
    assert "routes" in document and len(document["routes"]) == 2
    assert document["window_days"] == 7
    assert document["role"] == "validator:adr"


def test_usage_stats_empty_and_invalid_combinations(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(models_cmd, "resolve_project_root", lambda: tmp_path)
    runner, app = _runner()

    empty = runner.invoke(app, ["models", "--usage-stats"])
    assert empty.exit_code == 0
    assert "No usage records matched validator:adr" in empty.stdout

    for args in (["--days", "3"], ["--role", "coder"], ["--usage-stats", "--stats"],
                 ["--usage-stats", "--benchmark"], ["--usage-stats", "--check"],
                 ["--usage-stats", "--provenance"]):
        result = runner.invoke(app, ["models", *args])
        assert result.exit_code != 0


def test_stats_output_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(models_cmd, "models_stats_command", lambda args: 0)
    runner, app = _runner()
    result = runner.invoke(app, ["models", "--stats"])
    assert result.exit_code == 0
    assert result.stdout == ""
