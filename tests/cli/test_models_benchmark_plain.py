"""Tests for the single plain benchmark sample helper."""

from snodo.cli.commands.models_benchmark_plain import collect_plain_sample


def _result():
    return {
        "time_to_first_token": 1.25,
        "decode_tok_per_sec": 30.0,
        "overall_tok_per_sec": 20.0,
        "wall_seconds": 4.5,
    }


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
