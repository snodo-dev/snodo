"""Tests for opt-in long-context benchmark support."""

from types import SimpleNamespace

import pytest

from snodo.cli.commands.models_benchmark_context import make_context_prefix, print_context_results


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


def test_context_results_report_each_metric(capsys):
    result = {
        "context_pass": "cold", "time_to_first_token": 1.25,
        "wall_seconds": 4.5, "decode_tok_per_sec": 30.0,
        "overall_tok_per_sec": 20.0, "prompt_tokens": 1200,
    }
    print_context_results("fake/model", [result, {**result, "context_pass": "cache-warm"}])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Benchmark result: fake/model"
    assert [cell.strip() for cell in lines[1].split("|")] == [
        "Context", "Cache", "TTFT", "Decode", "Overall",
    ]
    assert [cell.strip() for cell in lines[3].split("|")] == [
        "-", "Cold", "1.25s", "30.0 t/s", "20.0 t/s",
    ]
    assert [cell.strip() for cell in lines[4].split("|")] == [
        "-", "Warm", "1.25s", "30.0 t/s", "20.0 t/s",
    ]
    assert "provider input tokens" not in "\n".join(lines)
    assert "4.50s" not in "\n".join(lines)


def test_context_results_group_context_sizes(capsys):
    results = [
        {"context_tokens": size, "context_pass": phase}
        for size in (1000, 2000)
        for phase in ("cold", "cache-warm")
    ]
    print_context_results("fake/model", results)
    lines = capsys.readouterr().out.splitlines()
    assert [line.split("|")[0].strip() for line in (lines[3], lines[4])] == ["1K", "1K"]
    assert lines[5] == ""
    assert [line.split("|")[0].strip() for line in (lines[6], lines[7])] == ["2K", "2K"]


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
