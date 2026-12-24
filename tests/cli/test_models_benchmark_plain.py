"""Tests for the single plain benchmark sample helper."""

import threading
import time

from snodo.cli.commands.models_benchmark_plain import (
    collect_plain_sample,
    plain_result_row,
)
from snodo.cli.commands.models_benchmark_sessions import SessionSlots


def _result(**overrides):
    base = {
        "time_to_first_token": 1.25,
        "decode_tok_per_sec": 30.0,
        "overall_tok_per_sec": 20.0,
        "wall_seconds": 4.5,
    }
    base.update(overrides)
    return base


def test_plain_sample_success_reports_row_and_sample():
    rows = []
    result = _result()
    results, samples = collect_plain_sample(
        "fake/model", "prompt", lambda model, prompt: result, on_row=rows.append
    )
    assert results == [result]
    assert samples == [{"run": 1, "ok": True, **result}]
    assert rows == [{
        "model": "fake/model",
        "context_tokens": None,
        "cache": None,
        "time_to_first_token": 1.25,
        "decode_tok_per_sec": 30.0,
        "overall_tok_per_sec": 20.0,
    }]


def test_plain_sample_failure_reports_stderr_and_failed_sample(capsys):
    def call(model, prompt):
        raise RuntimeError("boom")

    results, samples = collect_plain_sample("fake/model", "prompt", call)
    assert results == []
    assert samples == [{"run": 1, "ok": False, "error": "boom"}]
    assert capsys.readouterr().err.strip() == "Benchmark call failed: boom"


def test_plain_sample_on_row_is_optional():
    result = _result()
    results, samples = collect_plain_sample("fake/model", "prompt", lambda m, p: result)
    assert results == [result]
    assert samples == [{"run": 1, "ok": True, **result}]


def test_plain_result_row_passes_session_fields_when_present():
    result = _result(sessions=3, sessions_ok=2, total_tok_per_sec=12.5)
    row = plain_result_row("fake/model", result)
    assert row["sessions"] == 3
    assert row["sessions_ok"] == 2
    assert row["total_tok_per_sec"] == 12.5


def test_three_sessions_give_one_aggregated_row_and_numbered_samples():
    rows = []

    def call(model, prompt):
        return _result(
            time_to_first_token=1.0,
            decode_tok_per_sec=30.0,
            overall_tok_per_sec=20.0,
            output_tokens=100,
            wall_seconds=5.0,
        )

    results, samples = collect_plain_sample(
        "fake/model", "prompt", call, on_row=rows.append, sessions=3
    )

    assert len(results) == 3
    assert len(samples) == 3
    assert [sample["session"] for sample in samples] == [1, 2, 3]
    assert all(sample["sessions"] == 3 for sample in samples)
    assert all(sample["ok"] for sample in samples)
    assert len(rows) == 1
    row = rows[0]
    assert row["model"] == "fake/model"
    assert row["context_tokens"] is None
    assert row["cache"] is None
    assert row["sessions"] == 3
    assert row["sessions_ok"] == 3
    assert row["total_tok_per_sec"] == 60.0
    assert row["time_to_first_token"] == 1.0
    assert row["decode_tok_per_sec"] == 30.0
    assert row["overall_tok_per_sec"] == 20.0


def test_partial_failure_keeps_other_sessions_and_reports_named_error(capsys):
    rows = []

    calls = {"n": 0}
    lock = threading.Lock()

    def flaky(model, prompt):
        with lock:
            calls["n"] += 1
            n = calls["n"]
        if n == 2:
            raise RuntimeError("boom")
        return _result()

    results, samples = collect_plain_sample(
        "fake/model", "prompt", flaky, on_row=rows.append, sessions=3
    )

    assert len(results) == 2
    assert len(samples) == 3
    assert [sample["ok"] for sample in samples].count(False) == 1
    failed = next(sample for sample in samples if not sample["ok"])
    failed_session = failed["session"]
    assert failed == {
        "run": 1,
        "ok": False,
        "error": "boom",
        "session": failed_session,
        "sessions": 3,
    }
    assert (
        f"Benchmark call failed for session {failed_session}: boom"
        in capsys.readouterr().err
    )
    assert len(rows) == 1
    assert rows[0]["sessions"] == 3
    assert rows[0]["sessions_ok"] == 2


def test_all_sessions_failing_gives_no_row_and_three_failed_samples(capsys):
    rows = []

    def call(model, prompt):
        raise RuntimeError("down")

    results, samples = collect_plain_sample(
        "fake/model", "prompt", call, on_row=rows.append, sessions=3
    )

    assert results == []
    assert rows == []
    assert [sample["ok"] for sample in samples] == [False, False, False]
    assert [sample["session"] for sample in samples] == [1, 2, 3]
    assert all(sample["sessions"] == 3 for sample in samples)
    err = capsys.readouterr().err
    for session in (1, 2, 3):
        assert f"Benchmark call failed for session {session}: down" in err


def test_shared_slots_bound_calls_in_flight():
    state = {"in_flight": 0, "max": 0}
    lock = threading.Lock()

    def call(model, prompt):
        with lock:
            state["in_flight"] += 1
            state["max"] = max(state["max"], state["in_flight"])
        time.sleep(0.03)
        with lock:
            state["in_flight"] -= 1
        return _result()

    slots = SessionSlots(2)
    results, samples = collect_plain_sample(
        "fake/model", "prompt", call, sessions=5, slots=slots
    )

    assert len(results) == 5
    assert len(samples) == 5
    assert state["max"] <= 2
    assert state["max"] == 2
