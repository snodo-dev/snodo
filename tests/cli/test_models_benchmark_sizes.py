"""Repeatable context size benchmarks never call a real provider."""

import json

import pytest
import typer
from typer.testing import CliRunner

from snodo.cli.commands import models_benchmark_context, models_cmd
from tests.cli.test_models_benchmark_context import _benchmark_args, _prepare_command


@pytest.fixture
def setup_benchmark(monkeypatch):
    calls = []
    _prepare_command(monkeypatch, calls)
    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    return calls


def test_repeated_cli_sizes_sorted_deduplicated(setup_benchmark, monkeypatch):
    app = typer.Typer()
    models_cmd.register(app)
    output = CliRunner().invoke(
        app,
        [
            "--benchmark",
            "fake/model",
            "--context-tokens",
            "3000",
            "--context-tokens",
            "1000",
            "--context-tokens",
            "3000",
            "--context-tokens",
            "2000",
        ],
    )
    assert output.exit_code == 0, output.output
    assert [prompt for _, prompt in setup_benchmark] == [
        f"[{n}] original prompt" for n in (1000, 1000, 2000, 2000, 3000, 3000)
    ]
    rows = [line for line in output.output.splitlines() if " | " in line][1:]
    assert [(row.split("|")[0].strip(), row.split("|")[1].strip()) for row in rows] == [
        (f"{n}K", phase) for n in (1, 2, 3) for phase in ("Cold", "Warm")
    ]
    assert "3 context sizes" in output.output and "6 calls" in output.output
    assert "bill" in output.output.lower()


@pytest.mark.parametrize("bad", [0, 999, 1000001])
def test_invalid_size_rejected_before_calls(setup_benchmark, capsys, bad):
    assert models_cmd.models_benchmark_command(_benchmark_args([2000, bad, 1000])) == 1
    assert not setup_benchmark
    assert (
        "--context-tokens must be between 1,000 and 1,000,000."
        in capsys.readouterr().err
    )


def test_plain_int_json_samples(setup_benchmark, capsys):
    args = _benchmark_args(1000)
    args.json = True
    assert models_cmd.models_benchmark_command(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == "snodo.models-benchmark.v1"
    assert [(s["context_tokens"], s["context_pass"]) for s in payload["samples"]] == [
        (1000, "cold"),
        (1000, "cache-warm"),
    ]
    assert len(setup_benchmark) == 2


def test_failure_does_not_stop_other_sizes(setup_benchmark, monkeypatch, capsys):
    original = models_cmd._run_benchmark_call
    attempts = []

    def call(model, prompt):
        attempts.append(prompt)
        if len(attempts) == 1:
            raise RuntimeError("fake failure")
        return original(model, prompt)

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call)
    args = _benchmark_args([2000, 1000])
    args.json = True
    assert models_cmd.models_benchmark_command(args) == 0
    captured = capsys.readouterr()
    samples = json.loads(captured.out)["samples"]
    assert len(attempts) == 4 and len(setup_benchmark) == 3
    assert "fake failure" in captured.err
    assert [(s["context_tokens"], s.get("context_pass"), s["ok"]) for s in samples] == [
        (1000, None, False),
        (1000, "cache-warm", True),
        (2000, "cold", True),
        (2000, "cache-warm", True),
    ]


def test_streams_rows_before_next_call_and_flushes(setup_benchmark, monkeypatch, capsys):
    import sys

    original = models_cmd._run_benchmark_call
    output = sys.stdout
    flushes = []

    class TrackingOutput:
        def write(self, text):
            return output.write(text)

        def flush(self):
            flushes.append(output.getvalue())
            output.flush()

    monkeypatch.setattr(sys, "stdout", TrackingOutput())
    snapshots = []

    def call(model, prompt):
        snapshots.append(output.getvalue())
        return original(model, prompt)

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call)
    assert models_cmd.models_benchmark_command(_benchmark_args([1000, 2000])) == 0
    assert "Benchmark result: fake/model" in snapshots[0]
    assert "Context | Cache" in snapshots[0]
    assert "Cold" not in snapshots[0]
    assert "1K      | Cold" in snapshots[1]
    assert "1K      | Warm" in snapshots[2]
    text = output.getvalue()
    assert text.count("Benchmark result:") == 1
    assert "1K      | Warm" in text and "\n\n2K      | Cold" in text
    for context, phase in [("1K", "Cold"), ("1K", "Warm"), ("2K", "Cold"), ("2K", "Warm")]:
        assert any(f"{context}      | {phase}" in snapshot for snapshot in flushes)


def test_failure_skips_streamed_row_and_continues(setup_benchmark, monkeypatch, capsys):
    original = models_cmd._run_benchmark_call
    attempts = 0

    def call(model, prompt):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("fake failure")
        return original(model, prompt)

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call)
    assert models_cmd.models_benchmark_command(_benchmark_args([1000, 2000])) == 0
    captured = capsys.readouterr()
    assert "fake failure" in captured.err
    assert "1K      | Cold" not in captured.out
    assert "1K      | Warm" in captured.out
    assert "\n\n2K      | Cold" in captured.out
    assert "2K      | Warm" in captured.out


def test_json_is_silent_until_calls_finish(setup_benchmark, monkeypatch, capsys):
    original = models_cmd._run_benchmark_call

    def call(model, prompt):
        assert capsys.readouterr().out == ""
        return original(model, prompt)

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call)
    args = _benchmark_args([1000, 2000])
    args.json = True
    assert models_cmd.models_benchmark_command(args) == 0
    assert len(json.loads(capsys.readouterr().out)["samples"]) == 4


def test_all_failures_keep_error_and_exit_status(setup_benchmark, monkeypatch, capsys):
    def call(model, prompt):
        raise RuntimeError("fake failure")

    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call)
    assert models_cmd.models_benchmark_command(_benchmark_args(1000)) == 1
    captured = capsys.readouterr()
    assert "Benchmark result: fake/model" in captured.out
    assert " | Cold" not in captured.out and " | Warm" not in captured.out
    assert "All 2 benchmark run(s) failed." in captured.err


def test_adr_verdicts_follow_last_streamed_row(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_sizes import run_context_sizes

    monkeypatch.setattr(models_benchmark_context, "make_context_prefix", lambda model, n: "")

    def call(model, prompt, request):
        return {"tool_calls": [], "time_to_first_token": 0.1}

    assert run_context_sizes("fake/model", "prompt", [1000], 1, "adr-judge", False, call) == 0
    output = capsys.readouterr().out
    assert output.index("1K      | Warm") < output.index("verdict run 1")
