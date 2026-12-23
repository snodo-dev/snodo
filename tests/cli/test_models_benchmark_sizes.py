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
    results = []
    monkeypatch.setattr(
        models_benchmark_context,
        "print_context_results",
        lambda model, rows: results.extend(rows),
    )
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
    assert [(r["context_tokens"], r["context_pass"]) for r in results] == [
        (n, phase) for n in (1000, 2000, 3000) for phase in ("cold", "cache-warm")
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
