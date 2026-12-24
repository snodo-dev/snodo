"""CLI wiring tests for --parallel-sessions on a single-model benchmark."""

import json

import pytest

from snodo.cli.commands import models_benchmark_context, models_cmd
from snodo.cli.commands.models_cmd import models_benchmark_command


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
    return type("Args", (), base)()


def _result(**overrides):
    base = {
        "output_tokens": 50,
        "prompt_tokens": 11,
        "counts_basis": "test",
        "time_to_first_token": 0.5,
        "wall_seconds": 2.0,
        "decode_tok_per_sec": 10.0,
        "overall_tok_per_sec": 8.0,
    }
    base.update(overrides)
    return base


def _prepare_single(monkeypatch, call=None):
    calls = []

    def default_call(model, prompt):
        calls.append((model, prompt))
        return _result()

    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_name.resolve_benchmark_name",
        lambda args: ("p", None),
    )
    monkeypatch.setattr(
        "snodo.cli.commands.models_benchmark_name.select_benchmark_model",
        lambda *args: "p/m",
    )
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    monkeypatch.setattr(models_benchmark_context, "make_context_prefix", lambda m, n: f"[{n}] ")
    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call or default_call)
    return calls


def _rows(text):
    return [
        [cell.strip() for cell in line.split("|")]
        for line in text.splitlines()
        if " | " in line
    ][1:]


def test_context_sizes_with_sessions_prints_sess_total_and_aggregated_rows(
    monkeypatch, capsys
):
    calls = _prepare_single(monkeypatch)
    args = _args(context_tokens=[1000, 2000], parallel_sessions=3)

    assert models_benchmark_command(args) == 0
    out = capsys.readouterr().out
    assert "Sess" in out and "Total" in out
    rows = _rows(out)
    assert len(rows) == 4
    assert [(row[0], row[1]) for row in rows] == [
        ("1K", "Cold"),
        ("1K", "Warm"),
        ("2K", "Cold"),
        ("2K", "Warm"),
    ]
    assert all(row[5] == "3" for row in rows)
    assert all(row[6] == "75.0 t/s" for row in rows)
    assert len(calls) == 12


def test_plain_with_sessions_prints_table_header_and_one_aggregated_row(
    monkeypatch, capsys
):
    calls = _prepare_single(monkeypatch)
    args = _args(parallel_sessions=3)

    assert models_benchmark_command(args) == 0
    out = capsys.readouterr().out
    assert "Sess" in out and "Total" in out
    assert "Benchmark result: p/m" in out
    rows = _rows(out)
    assert len(rows) == 1
    assert rows[0][0] == "-" and rows[0][1] == "-"
    assert rows[0][5] == "3"
    assert rows[0][6] == "75.0 t/s"
    assert len(calls) == 3


@pytest.mark.parametrize("context_tokens, expected_samples", [(None, 3), ([1000], 6)])
def test_sessions_json_payload_carries_top_level_sessions(
    monkeypatch, capsys, context_tokens, expected_samples
):
    _prepare_single(monkeypatch)
    args = _args(json=True, context_tokens=context_tokens, parallel_sessions=3)

    assert models_benchmark_command(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == "snodo.models-benchmark.v1"
    assert payload["sessions"] == 3
    assert len(payload["samples"]) == expected_samples
    assert all(sample["sessions"] == 3 for sample in payload["samples"])
    assert all(sample["ok"] for sample in payload["samples"])


@pytest.mark.parametrize(
    "context_tokens, expected_message",
    [(None, "All 3 benchmark run(s) failed."), ([1000], "All 6 benchmark run(s) failed.")],
)
def test_all_sessions_failing_exits_one_with_existing_message(
    monkeypatch, capsys, context_tokens, expected_message
):
    def failing_call(model, prompt):
        raise RuntimeError("down")

    _prepare_single(monkeypatch, failing_call)
    args = _args(context_tokens=context_tokens, parallel_sessions=3)

    assert models_benchmark_command(args) == 1
    captured = capsys.readouterr()
    assert expected_message in captured.err
    assert "down" in captured.err


def test_plain_partial_session_failure_exits_zero(monkeypatch, capsys):
    import threading

    lock = threading.Lock()
    calls = {"n": 0}

    def call(model, prompt):
        with lock:
            calls["n"] += 1
            number = calls["n"]
        if number == 1:
            raise RuntimeError("boom")
        return _result()

    _prepare_single(monkeypatch, call)
    args = _args(parallel_sessions=3)

    assert models_benchmark_command(args) == 0
    captured = capsys.readouterr()
    assert "All 3 benchmark run(s) failed." not in captured.err
    rows = _rows(captured.out)
    assert len(rows) == 1
    assert rows[0][5] == "2 of 3"
    assert "boom" in captured.err


def test_sessions_one_context_output_matches_serial_behaviour(monkeypatch, capsys):
    calls = _prepare_single(monkeypatch)
    args = _args(context_tokens=[1000], parallel_sessions=1)

    assert models_benchmark_command(args) == 0
    out = capsys.readouterr().out
    assert "Sess" not in out and "Total" not in out
    rows = _rows(out)
    assert [(row[0], row[1]) for row in rows] == [("1K", "Cold"), ("1K", "Warm")]
    assert len(calls) == 2


def test_sessions_one_plain_output_keeps_report_and_benchmark_runs(
    monkeypatch, capsys
):
    calls = _prepare_single(monkeypatch)
    args = _args(parallel_sessions=1, benchmark_runs=2)

    assert models_benchmark_command(args) == 0
    out = capsys.readouterr().out
    assert "Sess" not in out and "Total" not in out
    assert "Benchmark result: p/m" in out
    assert "runs         2 succeeded / 2 attempted" in out
    assert not _rows(out)
    assert len(calls) == 2


def test_mixed_sessions_single_model_is_accepted(monkeypatch, capsys):
    calls = _prepare_single(monkeypatch)
    args = _args(parallel_sessions=3, mixed_sessions=True)

    assert models_benchmark_command(args) == 0
    assert len(calls) == 3
    assert "Sess" in capsys.readouterr().out
