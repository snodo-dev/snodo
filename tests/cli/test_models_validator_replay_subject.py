"""A replay binds the live validator's verdict to the baseline ticket."""

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.mark.parametrize("wrong", [False, True])
def test_benchmark_replay_binds_subject_and_reports_result(tmp_path, monkeypatch, capsys, wrong):
    from snodo.cli.commands import models_benchmark, models_validator_replay, models_validator_run
    from snodo.compiler.models import Validator
    from snodo.validators import runner
    from snodo.validators.verdict_subject import subject_id_from_instruction

    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True)
    (tmp_path / "file").write_text("recorded")
    subprocess.run(["git", "-C", str(tmp_path), "add", "file"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "baseline"], check=True, capture_output=True)
    sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    baseline_dir = tmp_path / ".snodo" / "baselines" / "plan" / "ticket"
    baseline_dir.mkdir(parents=True)
    (baseline_dir / "baseline.json").write_text(json.dumps({"schema": "snodo.task-baseline.v1", "task": "real-ticket"}))
    resolved = SimpleNamespace(spec="Check the ticket spec", phase="pre_execute", base_commit=sha,
                               head_commit=sha, result={"severity": "pass", "justification": "ok"})
    mode = SimpleNamespace(name="initial", tools=[], transitions={}, validators=[])
    protocol = SimpleNamespace(initial_mode="initial", get_mode=lambda name: mode)
    validator = Validator(validator_id="security", validator_type="security", criteria=["Check safety"], tools=["read_file"])
    monkeypatch.setattr(models_benchmark, "resolve_project_root", lambda: tmp_path)
    monkeypatch.setattr(models_validator_replay, "resolve_validator_replay_input", lambda *a: resolved)
    monkeypatch.setattr("snodo.cli.commands.load_protocol", lambda p: protocol)
    monkeypatch.setattr("snodo.infrastructure.state.read_state", lambda p: SimpleNamespace(current_mode="initial"))
    monkeypatch.setattr("snodo.cli.commands.models_benchmark_notice.print_validator_replay_notice", lambda *a: None)
    monkeypatch.setattr(models_validator_run, "resolve_validators", lambda *a: (mode, [validator]))
    monkeypatch.setattr(runner, "resolve_validator_completion", lambda: (None, None, SimpleNamespace(max_tokens=1000, max_tool_turns=1)))
    seen = []

    def stand_in(**kwargs):
        prompt = kwargs["messages"][0]["content"]
        subject = subject_id_from_instruction(prompt)
        seen.append((subject, prompt))
        call = MagicMock()
        call.id = "verdict"
        call.function.name = "submit_verdict"
        call.function.arguments = json.dumps({"task_id": "wrong" if wrong else subject, "severity": "pass", "justification": "ok"})
        response = MagicMock()
        response.choices[0].message.content = None
        response.choices[0].message.tool_calls = [call]
        response.choices[0].finish_reason = "tool_calls"
        response._hidden_params = {}
        return response

    original = models_validator_run.replay_validator
    def replay(*args, **kwargs):
        return original(*args, completion_fn=stand_in, **kwargs)
    monkeypatch.setattr(models_validator_run, "replay_validator", replay)
    status = models_benchmark.models_benchmark_run_command(SimpleNamespace(
        plan="plan", task="ticket", model="fake/model", validator="security", json=False,
    ))
    assert seen and seen[0][0] == "real-ticket"
    assert "Check the ticket spec" in seen[0][1]
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert status == int(wrong)
    assert last == ("Validator verdict: no result" if wrong else "Validator verdict: pass -> pass (same)")


def test_missing_verdict_is_unscored_in_json_and_human_output():
    from snodo.cli.commands.models_validator_compare import compare_validator_verdicts, json_record, render_human

    comparison = compare_validator_verdicts({"severity": "pass"}, {"severity": None, "error": True})
    payload = json_record(comparison)
    assert payload["schema"] == "snodo.models-validator-compare.v1"
    assert payload["candidate_severity"] == "none"
    assert payload["direction"] is None
    assert render_human(comparison).splitlines()[-1] == "Validator verdict: no result"
