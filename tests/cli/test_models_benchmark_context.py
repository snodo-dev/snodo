"""Tests for opt-in long-context benchmark support."""

from types import SimpleNamespace

import pytest

from snodo.cli.commands.models_benchmark_context import context_result_row, make_context_prefix


def _counter(model, text):
    return len(text.split())


def test_context_prefix_is_deterministic_and_near_target():
    first = make_context_prefix("fake/model", 1000, _counter)
    second = make_context_prefix("fake/model", 1000, _counter)
    assert first == second
    assert abs(_counter("fake/model", first) - 1000) <= 100


def test_unset_context_does_not_change_prompt():
    from snodo.cli.commands.models_cmd import _load_benchmark_prompt
    assert _load_benchmark_prompt().startswith("Write a Python implementation")


@pytest.mark.parametrize("phase, label", [("cold", "Cold"), ("cache-warm", "Warm")])
def test_context_result_row_maps_metrics(phase, label):
    result = {
        "context_tokens": 1000, "context_pass": phase, "time_to_first_token": 1.25,
        "wall_seconds": 4.5, "decode_tok_per_sec": 30.0, "overall_tok_per_sec": 20.0,
    }
    assert context_result_row(result) == {
        "context_tokens": 1000, "cache": label, "time_to_first_token": 1.25,
        "decode_tok_per_sec": 30.0, "overall_tok_per_sec": 20.0,
    }


def test_context_results_report_each_metric(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_sizes import run_context_sizes

    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_context.make_context_prefix", lambda model, n: ""
    )

    def call(model, prompt):
        return {
            "time_to_first_token": 1.25, "wall_seconds": 4.5,
            "decode_tok_per_sec": 30.0, "overall_tok_per_sec": 20.0,
            "prompt_tokens": 1200,
        }

    assert run_context_sizes("fake/model", "prompt", [1000], 1, "default", False, call) == 0
    output = capsys.readouterr().out
    lines = output[output.index("Benchmark result:"):].splitlines()
    assert lines[0] == "Benchmark result: fake/model"
    assert [cell.strip() for cell in lines[1].split("|")] == [
        "Context", "Cache", "TTFT", "Decode", "Overall",
    ]
    for line, phase in zip(lines[3:5], ("Cold", "Warm"), strict=True):
        assert [cell.strip() for cell in line.split("|")] == [
            "1K", phase, "1.25s", "30.0 t/s", "20.0 t/s",
        ]
    assert "provider input tokens" not in output
    assert "4.50s" not in output


def test_context_results_group_context_sizes(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_sizes import run_context_sizes

    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_context.make_context_prefix", lambda model, n: ""
    )
    assert run_context_sizes(
        "fake/model", "prompt", [1000, 2000], 1, "default", False, lambda model, prompt: {}
    ) == 0
    output = capsys.readouterr().out
    lines = output[output.index("Benchmark result:"):].splitlines()
    assert [[cell.strip() for cell in line.split("|")[:2]] for line in lines[3:5]] == [
        ["1K", "Cold"], ["1K", "Warm"],
    ]
    assert lines[5] == ""
    assert [[cell.strip() for cell in line.split("|")[:2]] for line in lines[6:8]] == [
        ["2K", "Cold"], ["2K", "Warm"],
    ]


def _benchmark_args(context_tokens=None):
    return SimpleNamespace(
        provider="fake", benchmark_model=None, id=None, id_contains=None,
        benchmark_runs=1, context_tokens=context_tokens, json=False,
    )


def _prepare_command(monkeypatch, calls):
    from snodo.cli.commands import models_benchmark_name, models_cmd
    monkeypatch.setattr(models_benchmark_name, "resolve_benchmark_name", lambda args: ("fake", None))
    monkeypatch.setattr(models_benchmark_name, "select_benchmark_model", lambda *args: "fake/model")
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "original prompt")
    def capture(model, prompt):
        calls.append((model, prompt))
        return {
            "time_to_first_token": 0.5, "wall_seconds": 1.0,
            "overall_tok_per_sec": 10.0, "prompt_tokens": 1001,
            "output_tokens": 10, "counts_basis": "provider-reported usage",
            "decode_tok_per_sec": 10.0, "reasoning_tokens": None, "answer_tokens": None,
            "time_to_first_answer_token": 0.5,
        }
    monkeypatch.setattr(models_cmd, "_run_benchmark_call", capture)


def test_context_option_runs_two_identical_prefix_calls(monkeypatch, capsys):
    from snodo.cli.commands.models_cmd import models_benchmark_command
    calls = []
    _prepare_command(monkeypatch, calls)
    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_context.make_context_prefix",
        lambda model, n: "fixed filler ",
    )
    assert models_benchmark_command(_benchmark_args(1000)) == 0
    assert len(calls) == 2
    assert calls[0] == calls[1]
    output = capsys.readouterr().out
    assert all(header in output for header in ("Context", "Cache", "TTFT", "Decode", "Overall"))
    assert "1K" in output and "Cold" in output and "Warm" in output
    assert "0.50s" in output and "10.0 t/s" in output
    assert "provider input tokens 1001" not in output


@pytest.mark.parametrize("value", [999, 1000001])
def test_context_option_rejects_out_of_range(monkeypatch, capsys, value):
    from snodo.cli.commands.models_cmd import models_benchmark_command
    calls = []
    _prepare_command(monkeypatch, calls)
    assert models_benchmark_command(_benchmark_args(value)) == 1
    assert not calls
    assert "between 1,000 and 1,000,000" in capsys.readouterr().err


def test_unset_context_sends_original_prompt(monkeypatch, capsys):
    from snodo.cli.commands.models_cmd import models_benchmark_command
    calls = []
    _prepare_command(monkeypatch, calls)
    assert models_benchmark_command(_benchmark_args()) == 0
    assert len(calls) == 1
    assert calls[0][1] == "original prompt"
    capsys.readouterr()


def test_context_runs_note_only_when_run_count_is_ignored(monkeypatch, capsys):
    from snodo.cli.commands.models_cmd import models_benchmark_command

    for context_tokens, runs, expected in [(1000, 3, True), (1000, 1, False), (None, 3, False)]:
        calls = []
        _prepare_command(monkeypatch, calls)
        args = _benchmark_args(context_tokens)
        args.benchmark_runs = runs
        assert models_benchmark_command(args) == 0
        captured = capsys.readouterr()
        note = "Long-context benchmark makes two calls (one cold and one cache-warm); --benchmark-runs is ignored."
        assert (note in captured.err) is expected


def test_context_runs_note_is_omitted_from_json(monkeypatch, capsys):
    from snodo.cli.commands.models_cmd import models_benchmark_command

    calls = []
    _prepare_command(monkeypatch, calls)
    args = _benchmark_args(1000)
    args.benchmark_runs = 3
    args.json = True
    assert models_benchmark_command(args) == 0
    captured = capsys.readouterr()
    assert "--benchmark-runs is ignored" not in captured.out
    assert "--benchmark-runs is ignored" not in captured.err
