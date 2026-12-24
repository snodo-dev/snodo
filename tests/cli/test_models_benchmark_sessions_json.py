"""Tests for the top-level sessions count in benchmark JSON payloads."""

import copy
from pathlib import Path

import pytest

from snodo.cli.commands.models_benchmark_report import benchmark_json_payload
from snodo.cli.commands.models_support import _benchmark_json_payload

PROMPT = "benchmark this prompt"
PROMPT_PATH = Path("prompt.txt")


def _sample(ok=True, **extra):
    if ok:
        return {
            "run": 1,
            "ok": True,
            "time_to_first_token": 0.2,
            "decode_tok_per_sec": 50.0,
            "overall_tok_per_sec": 40.0,
            **extra,
        }
    return {"run": 1, "ok": False, "error": "provider failed", **extra}


def _build(builder, samples):
    if builder is _benchmark_json_payload:
        return builder("openai/gpt-4o", PROMPT, samples, len(samples))
    return builder("openai/gpt-4o", PROMPT, samples, len(samples), PROMPT_PATH)


BUILDERS = [_benchmark_json_payload, benchmark_json_payload]


@pytest.mark.parametrize("builder", BUILDERS)
def test_no_sessions_key_without_session_fields(builder):
    payload = _build(builder, [_sample()])

    assert "sessions" not in payload


@pytest.mark.parametrize("builder", BUILDERS)
def test_no_sessions_key_when_sessions_is_one(builder):
    samples = [_sample(session=1, sessions=1)]

    payload = _build(builder, samples)

    assert "sessions" not in payload


@pytest.mark.parametrize("builder", BUILDERS)
def test_sessions_key_present_for_parallel_sessions(builder):
    samples = [
        _sample(run=1, session=1, sessions=3),
        _sample(run=2, session=2, sessions=3),
        _sample(run=3, session=3, sessions=3),
    ]

    payload = _build(builder, samples)

    assert payload["sessions"] == 3
    assert payload["schema"] == "snodo.models-benchmark.v1"


@pytest.mark.parametrize("builder", BUILDERS)
def test_samples_pass_through_unchanged(builder):
    samples = [
        _sample(run=1, session=1, sessions=3),
        _sample(run=2, ok=False, session=2, sessions=3),
    ]
    snapshot = copy.deepcopy(samples)

    payload = _build(builder, samples)

    assert payload["sessions"] == 3
    assert payload["samples"] == snapshot
    assert payload["samples"][0]["session"] == 1
    assert payload["samples"][1]["session"] == 2


@pytest.mark.parametrize("builder", BUILDERS)
def test_statistics_keep_median_and_mean_with_sessions(builder):
    samples = [
        _sample(
            run=1,
            session=1,
            sessions=3,
            time_to_first_token=1.0,
            decode_tok_per_sec=10.0,
            overall_tok_per_sec=20.0,
        ),
        _sample(
            run=2,
            session=2,
            sessions=3,
            time_to_first_token=3.0,
            decode_tok_per_sec=30.0,
            overall_tok_per_sec=40.0,
        ),
        _sample(run=3, ok=False, session=3, sessions=3),
    ]

    payload = _build(builder, samples)

    assert payload["sessions"] == 3
    assert payload["statistics"]["time_to_first_token"] == {"median": 2.0, "mean": 2.0}
    assert payload["statistics"]["decode_tok_per_sec"] == {"median": 20.0, "mean": 20.0}
    assert payload["statistics"]["overall_tok_per_sec"] == {"median": 30.0, "mean": 30.0}
