"""CLI validation tests for --parallel-sessions and --mixed-sessions."""

import json
from types import SimpleNamespace

import pytest

from snodo.cli.commands import models_benchmark_multi, models_cmd
from snodo.cli.commands.models_cmd import models_benchmark_command, models_command


def _args(**overrides):
    base = dict(
        benchmark=True,
        benchmark_model=None,
        provider="p",
        id="m",
        json=False,
        flush=False,
        benchmark_runs=1,
        benchmark_workload="default",
        parallel_sessions=1,
        mixed_sessions=False,
        context_tokens=None,
        id_contains=None,
        max_output_cost=None,
        min_output_cost=None,
        max_input_cost=None,
        min_context=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _prepare_single(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_name.resolve_benchmark_name",
        lambda args: ("p", None),
    )
    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_name.select_benchmark_model",
        lambda *args: "p/m",
    )
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    monkeypatch.setattr(
        models_cmd,
        "_run_benchmark_call",
        lambda model, prompt: calls.append(model) or {
            "output_tokens": 2,
            "prompt_tokens": 1,
            "counts_basis": "test",
            "time_to_first_token": 0.1,
            "wall_seconds": 0.2,
            "decode_tok_per_sec": 10.0,
            "overall_tok_per_sec": 10.0,
        },
    )
    return calls


@pytest.mark.parametrize("value", [1, 5, 10])
def test_valid_parallel_sessions_accepted(monkeypatch, value):
    calls = _prepare_single(monkeypatch)
    assert models_benchmark_command(_args(parallel_sessions=value)) == 0
    assert calls == ["p/m"] * value


def test_valid_mixed_sessions_accepted(monkeypatch):
    seen = {}

    def fake_runner(args, names, prompt, call):
        seen["args"] = args
        seen["names"] = names
        return 0

    monkeypatch.setattr(models_benchmark_multi, "run_multi_model_benchmark", fake_runner)
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    args = _args(
        benchmark_model="p/a,p/b",
        provider=None,
        id=None,
        parallel_sessions=3,
        mixed_sessions=True,
    )
    assert models_benchmark_command(args) == 0
    assert seen["args"] is args
    assert seen["names"] == ["p/a", "p/b"]


@pytest.mark.parametrize("value", [0, 11])
def test_out_of_range_parallel_sessions_text(monkeypatch, capsys, value):
    calls = _prepare_single(monkeypatch)
    assert models_benchmark_command(_args(parallel_sessions=value)) == 1
    assert not calls
    assert (
        "--parallel-sessions must be between 1 and 10."
        in capsys.readouterr().err
    )


@pytest.mark.parametrize("value", [0, 11])
def test_out_of_range_parallel_sessions_json(monkeypatch, capsys, value):
    calls = _prepare_single(monkeypatch)
    assert models_benchmark_command(_args(parallel_sessions=value, json=True)) == 1
    assert not calls
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == "snodo.models-benchmark.v1"
    assert payload["ok"] is False
    assert payload["error"] == "--parallel-sessions must be between 1 and 10."


@pytest.mark.parametrize(
    "overrides",
    [
        {"parallel_sessions": 2},
        {"mixed_sessions": True},
        {"parallel_sessions": 10, "mixed_sessions": True},
    ],
)
def test_sessions_options_require_benchmark(monkeypatch, capsys, overrides):
    args = SimpleNamespace(
        benchmark=False, provider=None, json=False, flush=False, **overrides
    )
    assert models_command(args) == 1
    assert (
        "--parallel-sessions and --mixed-sessions apply only with --benchmark."
        in capsys.readouterr().err
    )


def test_sessions_options_without_benchmark_json(monkeypatch, capsys):
    args = SimpleNamespace(
        benchmark=False,
        provider=None,
        json=True,
        flush=False,
        parallel_sessions=2,
        mixed_sessions=False,
    )
    assert models_command(args) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == (
        "--parallel-sessions and --mixed-sessions apply only with --benchmark."
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"parallel_sessions": 2},
        {"mixed_sessions": True},
        {"parallel_sessions": 4, "mixed_sessions": True},
    ],
)
def test_adr_judge_rejects_parallel_or_mixed_sessions(
    monkeypatch, capsys, overrides
):
    calls = _prepare_single(monkeypatch)
    args = _args(benchmark_workload="adr-judge", **overrides)
    assert models_benchmark_command(args) == 1
    assert not calls
    assert (
        "--workload adr-judge does not support --parallel-sessions."
        in capsys.readouterr().err
    )


def test_adr_judge_serial_defaults_still_accepted(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_adr_judge import load_fixture

    fixture = load_fixture()
    _prepare_single(monkeypatch)
    calls = []

    def fake_call(model, prompt, **kwargs):
        calls.append(kwargs["request"])
        return {
            "tool_calls": [
                {
                    "function": {
                        "name": "submit_verdict",
                        "arguments": {
                            "task_id": fixture["task_id"],
                            "severity": fixture["expected_severity"],
                            "justification": "ok",
                        },
                    }
                }
            ],
            "time_to_first_token": 0.1,
            "wall_seconds": 1.0,
            "output_tokens": 1,
            "prompt_tokens": 1,
            "counts_basis": "test",
            "decode_tok_per_sec": 1,
            "overall_tok_per_sec": 1,
        }

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", fake_call)
    args = _args(benchmark_workload="adr-judge")
    assert models_benchmark_command(args) == 0
    assert len(calls) == 1


def test_old_namespace_without_new_options_still_works(monkeypatch):
    calls = _prepare_single(monkeypatch)
    args = _args()
    del args.parallel_sessions
    del args.mixed_sessions
    assert models_benchmark_command(args) == 0
    assert calls == ["p/m"]
