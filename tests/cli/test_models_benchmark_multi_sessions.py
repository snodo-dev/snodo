"""Tests for parallel and mixed sessions in multi-model benchmarks."""

import json
import threading
import time
from types import SimpleNamespace

import pytest

from snodo.cli.commands import models_benchmark_context, models_benchmark_multi


def _result(**overrides):
    base = {
        "time_to_first_token": 0.5,
        "decode_tok_per_sec": 10.0,
        "overall_tok_per_sec": 8.0,
        "output_tokens": 20,
        "wall_seconds": 2.0,
    }
    base.update(overrides)
    return base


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
        return _result()

    return calls, call


def _args(**overrides):
    base = {
        "json": False,
        "benchmark_workload": "default",
        "context_tokens": None,
        "benchmark_runs": 1,
        "parallel_sessions": 1,
        "mixed_sessions": False,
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


def test_default_run_keeps_existing_output_and_order(setup, capsys):
    calls, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000, 2000]),
        ["p/a", "p/b"],
        "prompt",
        call,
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
    assert (
        "About to benchmark 2 models across 2 context sizes (8 calls)."
        in captured.out
    )
    assert "session" not in captured.out.lower()
    assert "Sess" not in captured.out and "Total" not in captured.out
    assert "cost p/a 4" in captured.out and "cost p/b 4" in captured.out


def test_three_models_with_sessions_run_one_at_a_time_without_mixed(setup, capsys):
    calls, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000], parallel_sessions=2),
        ["p/a", "p/b", "p/c"],
        "prompt",
        call,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert [model for model, _ in calls] == (
        ["p/a"] * 4 + ["p/b"] * 4 + ["p/c"] * 4
    )
    assert "About to benchmark 3 models across 1 context size (12 calls)." in captured.out
    assert "2 sessions per model" in captured.out
    assert "together" not in captured.out
    assert "cost p/a 4" in captured.out and "cost p/c 4" in captured.out
    assert "Sess" in captured.out and "Total" in captured.out
    rows = _rows(captured.out)
    assert [row[0] for row in rows] == ["p/a", "p/a", "p/b", "p/b", "p/c", "p/c"]


def test_mixed_sessions_obey_global_limit_and_overlap_models(setup, capsys):
    calls, _ = setup
    lock = threading.Lock()
    barrier = threading.Barrier(2, timeout=5)
    state = {"in_flight": 0, "max": 0}
    active_models = {}
    overlap = {"seen": False}

    def call(model, prompt):
        calls.append((model, prompt))
        with lock:
            state["in_flight"] += 1
            state["max"] = max(state["max"], state["in_flight"])
            active_models[model] = active_models.get(model, 0) + 1
        barrier.wait()
        with lock:
            if len(active_models) > 1:
                overlap["seen"] = True
            state["in_flight"] -= 1
            active_models[model] -= 1
            if active_models[model] == 0:
                del active_models[model]
        return _result()

    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(parallel_sessions=2, mixed_sessions=True),
        ["p/a", "p/b", "p/c"],
        "prompt",
        call,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 6
    assert state["max"] <= 2
    assert state["max"] == 2
    assert overlap["seen"]
    assert "About to benchmark 3 models with one fixed prompt (6 calls)." in captured.out
    assert "2 sessions per model" in captured.out
    assert "all models run together" in captured.out
    assert {row[0] for row in _rows(captured.out)} == {"p/a", "p/b", "p/c"}


def test_mixed_json_and_exit_follow_model_order_not_finish_order(setup, capsys):
    calls, _ = setup
    lock = threading.Lock()
    completed = {}
    finish_order = []

    def call(model, prompt):
        calls.append((model, prompt))
        time.sleep({"p/a": 0.06, "p/b": 0.02, "p/c": 0.0}[model])
        with lock:
            completed[model] = completed.get(model, 0) + 1
            if completed[model] == 2:
                finish_order.append(model)
        if model == "p/b":
            raise RuntimeError("provider failed")
        return _result()

    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(json=True, parallel_sessions=2, mixed_sessions=True),
        ["p/a", "p/b", "p/c"],
        "prompt",
        call,
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert [entry["model"] for entry in payload["models"]] == ["p/a", "p/b", "p/c"]
    assert [entry["ok"] for entry in payload["models"]] == [True, False, True]
    assert payload["models"][0]["sessions"] == 2
    assert payload["models"][0]["attempted_runs"] == 2
    assert finish_order[-1] == "p/a"


@pytest.mark.parametrize("mixed", [False, True])
def test_failing_model_is_isolated_in_both_modes(setup, capsys, mixed):
    calls, call = setup
    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(context_tokens=[1000], parallel_sessions=2, mixed_sessions=mixed),
        ["p/fail", "p/ok"],
        "prompt",
        call,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert {model for model, _ in calls} == {"p/fail", "p/ok"}
    assert {row[0] for row in _rows(captured.out)} == {"p/ok"}
    failed_lines = [
        line for line in captured.err.splitlines() if "failed" in line
    ]
    assert failed_lines
    assert all(line.endswith(": provider failed") for line in failed_lines)


def test_mixed_error_lines_stay_whole_with_several_failing_models(setup, capsys):
    calls, _ = setup

    def call(model, prompt):
        calls.append((model, prompt))
        if model in {"p/fail1", "p/fail2"}:
            raise RuntimeError("provider failed")
        return _result()

    code = models_benchmark_multi.run_multi_model_benchmark(
        _args(parallel_sessions=4, mixed_sessions=True),
        ["p/fail1", "p/fail2", "p/ok"],
        "prompt",
        call,
    )
    captured = capsys.readouterr()
    assert code == 0
    error_lines = [line for line in captured.err.splitlines() if line]
    assert len(error_lines) >= 4
    assert all(
        "Benchmark call failed for session" in line
        and line.endswith(": provider failed")
        for line in error_lines
    )
    assert {row[0] for row in _rows(captured.out)} == {"p/ok"}


def test_benchmark_runs_note_still_shown_with_sessions(setup, capsys):
    _, call = setup
    models_benchmark_multi.run_multi_model_benchmark(
        _args(
            context_tokens=[1000],
            benchmark_runs=3,
            parallel_sessions=2,
            mixed_sessions=True,
        ),
        ["p/a", "p/b"],
        "prompt",
        call,
    )
    captured = capsys.readouterr()
    assert "In a multi-model benchmark, --benchmark-runs is ignored." in captured.err
    assert "(8 calls)" in captured.out
