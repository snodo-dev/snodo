"""Tests for multi-model benchmark JSON payload helpers."""

from snodo.cli.commands.models_benchmark_multi_json import (
    multi_exit_code,
    multi_json_payload,
)
from snodo.cli.commands.models_support import _benchmark_json_payload

PROMPT = "benchmark this prompt"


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


def test_order_preserved_and_elements_match_single_payload():
    entries = [
        ("openai/gpt-4o", PROMPT, [_sample()], 1),
        ("anthropic/claude", PROMPT, [_sample(), _sample(ok=False)], 2),
    ]

    payload = multi_json_payload(entries)

    assert list(payload.keys()) == ["models"]
    assert [m["model"] for m in payload["models"]] == [
        "openai/gpt-4o",
        "anthropic/claude",
    ]
    for entry, model_payload in zip(entries, payload["models"]):
        assert model_payload == _benchmark_json_payload(*entry)


def test_failed_model_stays_false_while_others_remain():
    entries = [
        ("openai/gpt-4o", PROMPT, [_sample()], 1),
        ("broken/model", PROMPT, [_sample(ok=False)], 1),
    ]

    payload = multi_json_payload(entries)

    by_model = {m["model"]: m for m in payload["models"]}
    assert by_model["broken/model"]["ok"] is False
    assert by_model["broken/model"]["succeeded_runs"] == 0
    assert by_model["openai/gpt-4o"]["ok"] is True
    assert len(payload["models"]) == 2


def test_exit_code_all_failed_some_failed_none_failed():
    failed = multi_json_payload([("a", PROMPT, [_sample(ok=False)], 1)])
    mixed = multi_json_payload(
        [
            ("a", PROMPT, [_sample(ok=False)], 1),
            ("b", PROMPT, [_sample()], 1),
        ]
    )
    passed = multi_json_payload(
        [
            ("a", PROMPT, [_sample()], 1),
            ("b", PROMPT, [_sample()], 1),
        ]
    )

    assert multi_exit_code(failed) == 1
    assert multi_exit_code(mixed) == 0
    assert multi_exit_code(passed) == 0
