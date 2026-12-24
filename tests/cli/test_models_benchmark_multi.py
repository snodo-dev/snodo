"""Tests for running several models through one benchmark table."""

import json
from types import SimpleNamespace

import pytest

from snodo.cli.commands import models_benchmark_context, models_benchmark_multi


@pytest.fixture
def setup(monkeypatch):
    calls = []
    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    monkeypatch.setattr(
        models_benchmark_multi,
        "benchmark_cost_message",
        lambda model, runs: f"cost {model} {runs}",
    )
    monkeypatch.setattr(
        models_benchmark_multi,
        "select_benchmark_model",
        lambda provider, args: None if args.id == "missing" else f"{provider}/{args.id}",
    )

    def call(model, prompt):
        calls.append((model, prompt))
        if model == "p/fail":
            raise RuntimeError("provider failed")
        return {
            "time_to_first_token": 0.5,
            "decode_tok_per_sec": 10.0,
            "overall_tok_per_sec": 8.0,
        }

    return calls, call


def _args(**overrides):
    base = {
        "json": False,
        "benchmark_workload": "default",
        "context_tokens": None,
        "benchmark_runs": 1,
        "id": None,
        "id_contains": None,
        "max_output_cost": None,
        "min_output_cost": None,
        "max_input_cost": None,
        "min_context": None,
        "flush": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _rows(text):
    return [
        tuple(cell.strip() for cell in line.split("|")[:3])
        for line in text.splitlines()
        if " | " in line
    ][1:]


def test_two_models_two_sizes_stream_rows_grouped_in_order(setup, capsys):
    calls, call = setup
    names = ["p/a", "p/b"]
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000, 2000]), names, "prompt", call
    )
    captured = capsys.readouterr()
    assert code == 0
    assert [model for model, _ in calls] == ["p/a"] * 4 + ["p/b"] * 4
    assert _rows(captured.out) == [
        ("p/a", "1K", "Cold"),
        ("p/a", "1K", "Warm"),
        ("p/a", "2K", "Cold"),
        ("p/a", "2K", "Warm"),
        ("p/b", "1K", "Cold"),
        ("p/b", "1K", "Warm"),
        ("p/b", "2K", "Cold"),
        ("p/b", "2K", "Warm"),
    ]
    assert "About to benchmark 2 models across 2 context sizes (8 calls)." in captured.out
    assert captured.out.count("  model:  p/") == 2
    assert "cost p/a 4" in captured.out and "cost p/b 4" in captured.out


def test_failing_model_does_not_stop_next_model(setup, capsys):
    _, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000]), ["p/fail", "p/ok"], "prompt", call
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "provider failed" in captured.err
    assert any(row[0] == "p/ok" for row in _rows(captured.out))


def test_all_models_failing_returns_one(setup, capsys):
    _, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000]), ["p/fail"], "prompt", call
    )
    assert code == 1
    assert "provider failed" in capsys.readouterr().err


def test_unresolvable_name_is_skipped(setup, capsys):
    calls, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000]), ["p/missing", "p/ok"], "prompt", call
    )
    assert code == 0
    assert {model for model, _ in calls} == {"p/ok"}
    assert "About to benchmark 1 models" in capsys.readouterr().out


def test_no_sizes_gives_one_plain_row_with_dashes(setup, capsys):
    calls, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(), ["p/a", "p/b"], "prompt", call
    )
    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 2
    assert [(row[0], row[1], row[2]) for row in _rows(captured.out)] == [
        ("p/a", "-", "-"),
        ("p/b", "-", "-"),
    ]


def test_adr_judge_rejected_without_calls(setup, capsys):
    calls, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(benchmark_workload="adr-judge"), ["p/a", "p/b"], "prompt", call
    )
    assert code == 1
    assert not calls
    assert "--workload adr-judge supports one model." in capsys.readouterr().err


def test_json_prints_one_object_with_models_list(setup, capsys):
    _, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(json=True, context_tokens=[1000]), ["p/a", "p/b"], "prompt", call
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert len(payload["models"]) == 2
    assert [model["model"] for model in payload["models"]] == ["p/a", "p/b"]
    assert payload["schema"] == "snodo.models-benchmark.v1"
    assert captured.out.count("\n{") == 0
