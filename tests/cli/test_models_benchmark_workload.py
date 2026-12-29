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


def _benchmark_args(workload, json_mode=False, runs=1):
    from types import SimpleNamespace
    return SimpleNamespace(
        provider="p", benchmark=True, benchmark_model=None, benchmark_workload=workload,
        context_tokens=None, benchmark_runs=runs, parallel_sessions=1, mixed_sessions=False,
        id="m", id_contains=None, max_output_cost=None, min_output_cost=None,
        max_input_cost=None, min_context=None, flush=False, json=json_mode,
    )


def _fake_benchmark_run(monkeypatch, capsys, workload, json_mode=False):
    from types import SimpleNamespace
    from snodo.cli.commands import models_cmd
    fixture = load_fixture()
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "Write a FIFO queue.")
    monkeypatch.setattr(models_cmd, "_get_models", lambda *a, **kw: [{"id": "m", "full_string": "p/m"}])
    monkeypatch.setattr(
        "snodo.config.ConfigManager.get_providers",
        lambda self: {"p": SimpleNamespace(api_key="key")},
    )
    before, requests = [], []

    def fake(model, prompt, **kwargs):
        before.append(capsys.readouterr().out)
        requests.append(kwargs.get("request"))
        result = {
            "time_to_first_token": 0.1, "wall_seconds": 1.0, "output_tokens": 1,
            "prompt_tokens": 1, "counts_basis": "test", "decode_tok_per_sec": 1,
            "overall_tok_per_sec": 1,
        }
        if workload == "adr-judge":
            result["tool_calls"] = [{"function": {"name": "submit_verdict", "arguments": {
                "task_id": fixture["task_id"],
                "severity": fixture["expected_severity"],
                "justification": "ok",
            }}}]
        return result

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", fake)
    rc = models_cmd.models_benchmark_command(_benchmark_args(workload, json_mode=json_mode))
    return rc, before[0], capsys.readouterr().out, requests


def test_adr_judge_command_names_its_actual_prompt_before_and_after(monkeypatch, capsys):
    rc, before, after, requests = _fake_benchmark_run(monkeypatch, capsys, "adr-judge")
    assert rc == 0
    sent = "\n\n".join(message["content"] for message in requests[0][0])
    size = f"{len(sent)} chars"
    assert "workload: adr-judge" in before
    assert "judge a ticket against decision records" in before
    assert size in before
    assert "model_benchmark_adr_judge_fixture.txt" in before
    assert "FIFO queue" not in before
    assert "Benchmark result:" not in before
    assert "workload     adr-judge" in after
    assert "judge a ticket against decision records" in after
    assert size in after
    assert "model_benchmark_adr_judge_fixture.txt" in after
    assert "FIFO queue" not in after
    assert "verdict      match" in after
    assert "the model gave the expected verdict" in after


def test_default_workload_command_keeps_existing_prompt_output(monkeypatch, capsys):
    rc, before, after, requests = _fake_benchmark_run(monkeypatch, capsys, "default")
    assert rc == 0
    assert requests == [None]
    assert "'Write a FIFO queue.'" in before
    assert "model_benchmark_prompt.txt" in before
    assert "workload" not in before
    assert "'Write a FIFO queue.'" in after
    assert "model_benchmark_prompt.txt" in after
    assert "adr-judge" not in after
    assert "the model gave the expected verdict" not in after


def test_adr_judge_json_describes_the_prompt_that_was_sent(monkeypatch, capsys):
    import hashlib
    import json

    rc, before, after, requests = _fake_benchmark_run(
        monkeypatch, capsys, "adr-judge", json_mode=True
    )
    assert rc == 0 and before == ""
    sent = "\n\n".join(message["content"] for message in requests[0][0])
    payload = json.loads(after)
    assert payload["prompt"] == {
        "file": payload["prompt"]["file"],
        "chars": len(sent),
        "sha256": hashlib.sha256(sent.encode("utf-8")).hexdigest(),
    }
    assert payload["prompt"]["file"].endswith("model_benchmark_adr_judge_fixture.txt")
    for field in (
        "schema", "ok", "model", "snodo_version", "prompt", "attempted_runs",
        "succeeded_runs", "samples", "statistics",
    ):
        assert field in payload


def test_default_workload_json_keeps_existing_prompt_fields(monkeypatch, capsys):
    import hashlib
    import json

    rc, before, after, _ = _fake_benchmark_run(
        monkeypatch, capsys, "default", json_mode=True
    )
    assert rc == 0 and before == ""
    payload = json.loads(after)
    prompt = "Write a FIFO queue."
    assert payload["prompt"]["chars"] == len(prompt)
    assert payload["prompt"]["sha256"] == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    assert payload["prompt"]["file"].endswith("model_benchmark_prompt.txt")
