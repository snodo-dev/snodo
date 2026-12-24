"""Tests for measured model evidence sentences and description composition.

FILE: tests/infrastructure/test_model_evidence.py
"""

from snodo.infrastructure.model_evidence import (
    build_evidence_sentence,
    compose_description,
)


def test_full_sentence_is_exact():
    sentence = build_evidence_sentence(
        window_hours=3,
        calls=412,
        avg_seconds=12.04,
        avg_output_tokens=798,
        error_rate=0.041,
        warn_rate=0.222,
        block_rate=0.001,
        verdicts=27,
    )
    assert sentence == (
        "Last 3h: 412 calls, avg 12.0 s, about 800 output tokens, "
        "4% errors, 22% warn and 0% block over 27 verdicts."
    )


def test_no_calls_sentence():
    sentence = build_evidence_sentence(3, 0, None, None, None, None, None, None)
    assert sentence == "No calls in the last 3h."


def test_missing_values_are_left_out():
    sentence = build_evidence_sentence(2, 5, None, 1000, None, None, None, None)
    assert sentence == "Last 2h: 5 calls, about 1000 output tokens."


def test_verdict_shares_need_at_least_ten_verdicts():
    nine = build_evidence_sentence(
        1, 10, 1.0, 100, 0.0, 0.5, 0.5, 9
    )
    assert nine == "Last 1h: 10 calls, avg 1.0 s, about 100 output tokens, 0% errors."

    ten = build_evidence_sentence(
        1, 10, 1.0, 100, 0.0, 0.5, 0.5, 10
    )
    assert ten == (
        "Last 1h: 10 calls, avg 1.0 s, about 100 output tokens, 0% errors, "
        "50% warn and 50% block over 10 verdicts."
    )


def test_zero_window_returns_none():
    assert build_evidence_sentence(0, 1, 1.0, 10, 0.0, 0.0, 0.0, 10) is None


def test_compose_with_short_base_keeps_both():
    assert compose_description("Last 3h: no calls.", "fast model") == (
        "Last 3h: no calls. fast model"
    )


def test_compose_trims_long_base_to_limit():
    evidence = "Last 3h: no calls."
    base = "x" * 100
    result = compose_description(evidence, base, limit=50)
    assert result.startswith(evidence + " ")
    assert len(result) <= 50
    assert result == (evidence + " " + "x" * (50 - len(evidence) - 1))


def test_compose_with_no_base_returns_evidence():
    assert compose_description("Last 3h: no calls.", None) == "Last 3h: no calls."
    assert compose_description("Last 3h: no calls.", "") == "Last 3h: no calls."


def test_compose_with_no_evidence_returns_base_unchanged():
    base = "y" * 900
    assert compose_description(None, base) == base
    assert compose_description("", base) == base


def test_sentence_never_exceeds_220_characters():
    sentence = build_evidence_sentence(
        10**50,
        10**50,
        1.2345,
        10**50,
        0.999,
        0.888,
        0.777,
        10**50,
    )
    assert sentence is not None
    assert len(sentence) <= 220
    sentence.encode("ascii")


def test_composed_text_never_exceeds_limit():
    evidence = build_evidence_sentence(3, 0, None, None, None, None, None, None)
    assert evidence is not None
    for limit in (len(evidence), len(evidence) + 1, 120, 500):
        composed = compose_description(evidence, "z" * 1000, limit=limit)
        assert len(composed) <= max(limit, len(evidence))
