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


def test_collect_context_samples_runs_sizes_ascending_cold_then_warm(monkeypatch):
    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    calls = []

    def call(model, prompt):
        calls.append((model, prompt))
        return {
            "time_to_first_token": 0.5,
            "decode_tok_per_sec": 10.0,
            "overall_tok_per_sec": 8.0,
        }

    results, samples, first_prompt = collect_context_samples(
        "fake/model", "prompt", [2000, 1000], 1, "default", call
    )
    assert calls == [
        ("fake/model", f"[{n}] prompt") for n in (1000, 1000, 2000, 2000)
    ]
    assert [
        (result["context_tokens"], result["context_pass"]) for result in results
    ] == [
        (1000, "cold"),
        (1000, "cache-warm"),
        (2000, "cold"),
        (2000, "cache-warm"),
    ]
    assert [
        (sample["run"], sample["context_tokens"], sample["context_pass"], sample["ok"])
        for sample in samples
    ] == [
        (1, 1000, "cold", True),
        (2, 1000, "cache-warm", True),
        (3, 2000, "cold", True),
        (4, 2000, "cache-warm", True),
    ]
    assert first_prompt == "[1000] prompt"


def test_collect_context_samples_records_failure_and_continues(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    attempts = []

    def call(model, prompt):
        attempts.append(prompt)
        if len(attempts) == 1:
            raise RuntimeError("fake failure")
        return {
            "time_to_first_token": 0.5,
            "decode_tok_per_sec": 10.0,
            "overall_tok_per_sec": 8.0,
        }

    results, samples, _ = collect_context_samples(
        "fake/model", "prompt", [1000, 2000], 1, "default", call
    )
    assert len(attempts) == 4
    assert len(results) == 3
    assert samples[0] == {
        "run": 1,
        "ok": False,
        "error": "fake failure",
        "context_tokens": 1000,
    }
    assert [sample["ok"] for sample in samples] == [False, True, True, True]
    assert "Benchmark run 1/4 failed: fake failure" in capsys.readouterr().err


def test_collect_context_samples_on_row_includes_model_for_successes_only(monkeypatch):
    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    attempts = 0

    def call(model, prompt):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("fake failure")
        return {
            "time_to_first_token": 0.5,
            "decode_tok_per_sec": 10.0,
            "overall_tok_per_sec": 8.0,
        }

    rows = []
    collect_context_samples(
        "fake/model",
        "prompt",
        [1000, 2000],
        1,
        "default",
        call,
        on_row=rows.append,
    )
    assert [(row["context_tokens"], row["cache"]) for row in rows] == [
        (1000, "Warm"),
        (2000, "Cold"),
        (2000, "Warm"),
    ]
    assert all(row["model"] == "fake/model" for row in rows)
    assert rows[0] == {
        "context_tokens": 1000,
        "cache": "Warm",
        "time_to_first_token": 0.5,
        "decode_tok_per_sec": 10.0,
        "overall_tok_per_sec": 8.0,
        "model": "fake/model",
    }


def _session_result(**overrides):
    base = {
        "time_to_first_token": 0.5,
        "decode_tok_per_sec": 10.0,
        "overall_tok_per_sec": 8.0,
        "output_tokens": 20,
        "wall_seconds": 2.0,
    }
    base.update(overrides)
    return base


def test_context_sessions_three_gives_one_cold_and_warm_row_per_size(monkeypatch):
    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    rows = []

    def call(model, prompt):
        return _session_result()

    results, samples, _ = collect_context_samples(
        "fake/model",
        "prompt",
        [2000, 1000],
        1,
        "default",
        call,
        on_row=rows.append,
        sessions=3,
    )

    assert len(results) == 12
    assert len(samples) == 12
    assert [(row["context_tokens"], row["cache"]) for row in rows] == [
        (1000, "Cold"),
        (1000, "Warm"),
        (2000, "Cold"),
        (2000, "Warm"),
    ]
    assert all(row["sessions"] == 3 for row in rows)
    assert all(row["sessions_ok"] == 3 for row in rows)
    assert all(row["model"] == "fake/model" for row in rows)
    assert all(row["total_tok_per_sec"] == 30.0 for row in rows)
    assert [sample["session"] for sample in samples] == [1, 2, 3] * 4
    assert all(sample["sessions"] == 3 for sample in samples)
    assert [sample["run"] for sample in samples] == list(range(1, 13))
    assert [
        (sample["context_tokens"], sample["context_pass"]) for sample in samples
    ] == [
        (1000, "cold"),
        (1000, "cold"),
        (1000, "cold"),
        (1000, "cache-warm"),
        (1000, "cache-warm"),
        (1000, "cache-warm"),
        (2000, "cold"),
        (2000, "cold"),
        (2000, "cold"),
        (2000, "cache-warm"),
        (2000, "cache-warm"),
        (2000, "cache-warm"),
    ]


def test_context_sessions_warm_starts_only_after_all_cold_sessions_return(monkeypatch):
    import threading

    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    lock = threading.Lock()
    calls_per_prompt = {}
    started = []
    finished = []
    cold_barrier = threading.Barrier(3, timeout=5)
    warm_barrier = threading.Barrier(3, timeout=5)

    def call(model, prompt):
        with lock:
            number = calls_per_prompt.get(prompt, 0) + 1
            calls_per_prompt[prompt] = number
            phase = "cold" if number <= 3 else "warm"
            started.append((prompt, phase, number))
        if phase == "cold":
            cold_barrier.wait()
        else:
            warm_barrier.wait()
        with lock:
            finished.append((prompt, phase, number))
        return _session_result()

    collect_context_samples(
        "fake/model", "prompt", [1000], 1, "default", call, sessions=3
    )

    cold_starts = [entry for entry in started if entry[1] == "cold"]
    warm_starts = [entry for entry in started if entry[1] == "warm"]
    cold_finishes = [entry for entry in finished if entry[1] == "cold"]
    assert len(cold_starts) == 3 and len(warm_starts) == 3
    first_warm_index = started.index(warm_starts[0])
    assert started[:3] == cold_starts
    assert started[3:] == warm_starts
    assert len(cold_finishes) == 3
    assert all(
        finished.index(entry) < first_warm_index for entry in cold_finishes
    )
    assert finished[:3] == cold_finishes


def test_context_sessions_partial_failure_keeps_row_from_others(monkeypatch, capsys):
    import threading

    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    lock = threading.Lock()
    calls = {"cold": 0}
    rows = []

    def call(model, prompt):
        with lock:
            calls["cold"] += 1
            number = calls["cold"]
        if number == 2:
            raise RuntimeError("boom")
        return _session_result()

    results, samples, _ = collect_context_samples(
        "fake/model",
        "prompt",
        [1000],
        1,
        "default",
        call,
        on_row=rows.append,
        sessions=3,
    )

    assert len(results) == 5
    assert len(samples) == 6
    failed = [sample for sample in samples if not sample["ok"]]
    assert len(failed) == 1
    assert failed[0]["error"] == "boom"
    assert failed[0]["sessions"] == 3
    assert failed[0]["context_tokens"] == 1000
    assert "context_pass" not in failed[0]
    assert [row["sessions"] for row in rows] == [3, 3]
    assert [row["sessions_ok"] for row in rows] == [2, 3]
    err = capsys.readouterr().err
    assert f"session {failed[0]['session']}" in err
    assert "boom" in err


def test_context_sessions_all_failing_gives_no_row(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    rows = []

    def call(model, prompt):
        raise RuntimeError("down")

    results, samples, _ = collect_context_samples(
        "fake/model",
        "prompt",
        [1000, 2000],
        1,
        "default",
        call,
        on_row=rows.append,
        sessions=3,
    )

    assert results == []
    assert rows == []
    assert len(samples) == 12
    assert all(not sample["ok"] for sample in samples)
    assert [sample["session"] for sample in samples] == [1, 2, 3] * 4
    assert all(sample["sessions"] == 3 for sample in samples)
    err = capsys.readouterr().err
    for session in (1, 2, 3):
        assert f"session {session}" in err
        assert "down" in err


def test_context_sessions_shared_slots_bound_calls_in_flight(monkeypatch):
    import threading
    import time

    from snodo.cli.commands.models_benchmark_sizes import collect_context_samples
    from snodo.cli.commands.models_benchmark_sessions import SessionSlots

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )
    state = {"in_flight": 0, "max": 0}
    lock = threading.Lock()
    rows = []

    def call(model, prompt):
        with lock:
            state["in_flight"] += 1
            state["max"] = max(state["max"], state["in_flight"])
        time.sleep(0.02)
        with lock:
            state["in_flight"] -= 1
        return _session_result()

    results, samples, _ = collect_context_samples(
        "fake/model",
        "prompt",
        [1000],
        1,
        "default",
        call,
        on_row=rows.append,
        sessions=5,
        slots=SessionSlots(2),
    )

    assert len(results) == 10
    assert len(samples) == 10
    assert state["max"] <= 2
    assert state["max"] == 2
    assert len(rows) == 2
    assert all(row["sessions"] == 5 for row in rows)
    assert all(row["sessions_ok"] == 5 for row in rows)


def test_run_context_sizes_announces_session_calls_and_table_columns(monkeypatch, capsys):
    from snodo.cli.commands.models_benchmark_sizes import run_context_sizes

    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix", lambda model, n: f"[{n}] "
    )

    def call(model, prompt):
        return _session_result()

    assert (
        run_context_sizes(
            "fake/model", "prompt", [1000], 1, "default", False, call, sessions=3
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "(6 run(s))" in output
    assert "Sess" in output and "Total" in output
    assert output.count(" | Cold") == 1
    assert output.count(" | Warm") == 1
