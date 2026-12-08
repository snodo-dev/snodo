from snodo.cli.commands.models_benchmark_adr_judge import load_fixture
from snodo.cli.commands.models_benchmark_workload import WORKLOADS, verdict, workload_request


def test_default_workload_is_the_existing_prompt_request():
    messages, tools, fixture = workload_request("default", "old prompt")
    assert messages == [{"role": "user", "content": "old prompt"}]
    assert tools is fixture is None
    assert WORKLOADS == ("default", "adr-judge")


def test_adr_judge_supplies_fixture_messages_and_tool():
    messages, tools, fixture = workload_request("adr-judge", "unused")
    assert len(messages) == 2
    assert fixture["ticket"] in messages[-1]["content"]
    assert tools[0]["function"]["name"] == "submit_verdict"


def test_verdict_column_values():
    fixture = load_fixture()
    def call(task_id, severity):
        return {"tool_calls": [{"function": {"name": "submit_verdict", "arguments": {
            "task_id": task_id, "severity": severity, "justification": "reason",
        }}}]}
    assert verdict(call(fixture["task_id"], fixture["expected_severity"]), fixture) == "match"
    assert verdict(call("wrong", fixture["expected_severity"]), fixture) == "mismatch"
    assert verdict({"tool_calls": []}, fixture) == "malformed"


def test_invalid_workload_names_allowed_values():
    try:
        workload_request("unknown", "prompt")
    except ValueError as exc:
        assert "default, adr-judge" in str(exc)
    else:
        raise AssertionError("unknown workload accepted")


def test_context_prefixes_fixture_and_preserves_scoring_for_two_calls():
    messages, tools, fixture = workload_request("adr-judge", "unused", 20)
    assert messages[-1]["content"].startswith("context context")
    assert tools[0]["function"]["name"] == "submit_verdict"
    assert verdict({"tool_calls": []}, fixture) == "malformed"


def test_command_rejects_unknown_workload_before_any_call(monkeypatch, capsys):
    from types import SimpleNamespace
    from snodo.cli.commands import models_cmd
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    monkeypatch.setattr(models_cmd, "_get_models", lambda *a, **kw: [{"id": "m", "full_string": "p/m"}])
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"p": SimpleNamespace(api_key="key")})
    args = SimpleNamespace(provider="p", benchmark=True, benchmark_model=None, benchmark_workload="bad",
                           id="m", id_contains=None, max_output_cost=None, min_output_cost=None,
                           max_input_cost=None, min_context=None, flush=False)
    assert models_cmd.models_benchmark_command(args) == 1
    assert "default, adr-judge" in capsys.readouterr().err


def test_command_scores_both_context_calls_and_prints_verdict(monkeypatch, capsys):
    from types import SimpleNamespace
    from snodo.cli.commands import models_cmd
    fixture = load_fixture()
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    monkeypatch.setattr(models_cmd, "_get_models", lambda *a, **kw: [{"id": "m", "full_string": "p/m"}])
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"p": SimpleNamespace(api_key="key")})
    calls = []
    def fake(model, prompt, **kwargs):
        calls.append(kwargs["request"])
        return {"tool_calls": [{"function": {"name": "submit_verdict", "arguments": {
            "task_id": fixture["task_id"], "severity": fixture["expected_severity"], "justification": "ok",
        }}}], "time_to_first_token": 0.1, "wall_seconds": 1.0, "output_tokens": 1,
        "prompt_tokens": 1, "decode_tok_per_sec": 1, "overall_tok_per_sec": 1}
    monkeypatch.setattr(models_cmd, "_run_benchmark_call", fake)
    args = SimpleNamespace(provider="p", benchmark=True, benchmark_model=None, benchmark_workload="adr-judge",
                           context_tokens=1000, benchmark_runs=1, id="m", id_contains=None,
                           max_output_cost=None, min_output_cost=None, max_input_cost=None, min_context=None, flush=False)
    assert models_cmd.models_benchmark_command(args) == 0
    assert len(calls) == 2
    assert all(req[1][0]["function"]["name"] == "submit_verdict" for req in calls)
    assert "verdict run 1 match" in capsys.readouterr().out
