"""Tests for the timer rules of fast reports while Now is open (ADR 081)."""

import pytest

from snodo.infrastructure.liveness_now_rhythm import (
    DEFAULT_INTERVAL_SECONDS,
    MAX_INTERVAL_SECONDS,
    MIN_INTERVAL_SECONDS,
    NowRhythm,
)


def _start(rhythm: NowRhythm, at: float = 100.0, **answer) -> None:
    answer.setdefault("now", True)
    rhythm.record_snapshot_answer(answer, at)


def test_starts_off_and_does_nothing_until_now_is_true():
    rhythm = NowRhythm()
    assert rhythm.active is False
    assert rhythm.is_due(0.0) is False
    assert rhythm.seconds_until_next(0.0) is None

    rhythm.record_snapshot_answer({}, 0.0)
    assert rhythm.active is False
    assert rhythm.is_due(1000.0) is False


def test_now_true_starts_and_two_false_answers_reset_to_zero():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    assert rhythm.is_due(100.0) is True
    assert rhythm.seconds_until_next(100.0) == 0.0

    rhythm.record_fast_answer({"now": True}, 100.0)
    assert rhythm.is_due(100.0) is False
    assert rhythm.seconds_until_next(100.0) == 10.0

    rhythm.record_snapshot_answer({}, 101.0)
    rhythm.record_snapshot_answer({"now": False}, 102.0)
    assert rhythm.misses == 2
    rhythm.record_snapshot_answer({"now": True}, 103.0)
    assert rhythm.misses == 0
    assert rhythm.is_due(103.0) is True

    rhythm.record_fast_answer({"now": True}, 103.0)
    rhythm.record_fast_answer({}, 113.0)
    rhythm.record_fast_answer({"now": 1}, 123.0)
    assert rhythm.misses == 2
    assert rhythm.active is True
    assert rhythm.is_due(133.0) is True
    assert rhythm.seconds_until_next(123.0) == 10.0


@pytest.mark.parametrize("value", [False, None, 1, "true", [], {}])
def test_any_value_other_than_true_counts_as_a_miss(value):
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)
    rhythm.record_fast_answer({"now": value}, 110.0)
    assert rhythm.misses == 1
    assert rhythm.active is True


def test_snapshot_and_fast_answers_share_three_miss_limit():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)

    rhythm.record_snapshot_answer({}, 101.0)
    assert rhythm.active is True
    rhythm.record_fast_answer({}, 110.0)
    assert rhythm.active is True
    assert rhythm.misses == 2

    rhythm.record_fast_answer({}, 120.0)
    assert rhythm.active is False
    assert rhythm.misses == 3
    assert rhythm.is_due(1000.0) is False
    assert rhythm.seconds_until_next(1000.0) is None


def test_failed_fast_report_counts_and_three_failures_stop():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)

    rhythm.record_fast_failure(110.0)
    assert rhythm.misses == 1
    assert rhythm.active is True
    assert rhythm.seconds_until_next(110.0) == 10.0

    rhythm.record_fast_failure(120.0)
    assert rhythm.misses == 2
    assert rhythm.active is True

    rhythm.record_fast_failure(130.0)
    assert rhythm.misses == 3
    assert rhythm.active is False
    assert rhythm.is_due(1000.0) is False


def test_429_to_fast_report_changes_nothing_and_keeps_time():
    rhythm = NowRhythm()
    _start(rhythm, 100.0, every_seconds=20)
    rhythm.record_fast_answer({"now": True, "every_seconds": 20}, 100.0)
    rhythm.record_fast_answer({"now": False, "every_seconds": 20}, 120.0)
    rhythm.record_fast_answer({"now": False, "every_seconds": 20}, 140.0)
    assert rhythm.misses == 2
    assert rhythm.interval == 20.0
    assert rhythm.seconds_until_next(140.0) == 20.0

    rhythm.record_fast_answer(
        {"now": True, "every_seconds": 5}, 160.0, status=429,
    )
    assert rhythm.misses == 2
    assert rhythm.interval == 20.0
    assert rhythm.active is True
    assert rhythm.seconds_until_next(160.0) == 20.0
    assert rhythm.is_due(179.9) is False
    assert rhythm.is_due(180.0) is True

    rhythm.record_fast_answer({"now": True, "every_seconds": 20}, 180.0)
    assert rhythm.misses == 0
    rhythm.record_fast_answer({"now": False, "every_seconds": 20}, 200.0)
    rhythm.record_fast_answer({"now": False, "every_seconds": 20}, 220.0)
    assert rhythm.active is True


def test_429_does_not_count_as_one_of_the_misses():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)
    rhythm.record_fast_answer({}, 110.0)
    rhythm.record_fast_answer({"now": False}, 120.0, status=429)
    assert rhythm.misses == 1
    rhythm.record_fast_answer({}, 130.0)
    assert rhythm.misses == 2
    assert rhythm.active is True


@pytest.mark.parametrize("status", [400, 404])
def test_400_or_404_stops_for_good_even_after_now_true(status):
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)

    rhythm.record_fast_answer({}, 110.0, status=status)
    assert rhythm.active is False
    assert rhythm.stopped_for_good is True
    assert rhythm.is_due(1000.0) is False

    rhythm.record_snapshot_answer({"now": True}, 1000.0)
    assert rhythm.active is False
    assert rhythm.is_due(1000.0) is False
    rhythm.record_fast_answer({"now": True}, 1001.0)
    assert rhythm.active is False


@pytest.mark.parametrize(
    ("given", "expected"),
    [(20, 20.0), (5, 10.0), (600, 60.0), (10, 10.0), (60, 60.0)],
)
def test_every_seconds_is_clamped_between_ten_and_sixty(given, expected):
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True, "every_seconds": given}, 100.0)
    assert rhythm.interval == expected
    assert rhythm.seconds_until_next(100.0) == expected
    assert rhythm.is_due(100.0 + expected - 0.1) is False
    assert rhythm.is_due(100.0 + expected) is True


@pytest.mark.parametrize("value", ["20", True, False, None, [], {}])
def test_non_numeric_every_seconds_is_ignored(value):
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True, "every_seconds": 20}, 100.0)
    assert rhythm.interval == 20.0
    rhythm.record_fast_answer(
        {"now": True, "every_seconds": value}, 120.0,
    )
    assert rhythm.interval == 20.0
    assert rhythm.seconds_until_next(120.0) == 20.0


def test_missing_every_seconds_sets_interval_back_to_ten():
    rhythm = NowRhythm()
    _start(rhythm, 100.0, every_seconds=30)
    assert rhythm.interval == 30.0
    rhythm.record_fast_answer({"now": True}, 100.0)
    assert rhythm.interval == DEFAULT_INTERVAL_SECONDS
    assert rhythm.seconds_until_next(100.0) == 10.0

    rhythm.record_fast_answer({"now": True, "every_seconds": 30}, 110.0)
    rhythm.record_snapshot_answer({"now": True}, 140.0)
    assert rhythm.interval == 10.0


def test_snapshot_answer_with_now_true_is_due_immediately():
    rhythm = NowRhythm()
    rhythm.record_snapshot_answer({"now": True, "every_seconds": 20}, 500.0)
    assert rhythm.is_due(500.0) is True
    assert rhythm.seconds_until_next(500.0) == 0.0
    assert rhythm.interval == 20.0


def test_one_last_report_when_nothing_runs_then_off_until_now_true():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)
    assert rhythm.is_due(105.0) is False

    assert rhythm.is_due(105.0, running=False) is True
    assert rhythm.seconds_until_next(105.0, running=False) == 0.0

    rhythm.record_fast_answer({"now": True}, 105.0, running=False)
    assert rhythm.active is False
    assert rhythm.is_due(105.0, running=False) is False
    assert rhythm.seconds_until_next(105.0, running=False) is None

    rhythm.record_snapshot_answer({"now": True}, 200.0)
    assert rhythm.active is True
    assert rhythm.is_due(200.0) is True


def test_last_report_failure_also_stops_and_miss_counts():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)
    rhythm.record_fast_failure(105.0, running=False)
    assert rhythm.active is False
    assert rhythm.is_due(105.0, running=False) is False


def test_last_report_429_stops_after_that_report():
    rhythm = NowRhythm()
    _start(rhythm, 100.0)
    rhythm.record_fast_answer({"now": True}, 100.0)
    rhythm.record_fast_answer({}, 105.0, status=429, running=False)
    assert rhythm.active is False
    assert rhythm.is_due(105.0, running=False) is False


def test_non_json_or_other_answers_are_misses_and_reset_interval():
    rhythm = NowRhythm()
    _start(rhythm, 100.0, every_seconds=30)
    rhythm.record_fast_answer({"now": True, "every_seconds": 30}, 100.0)
    assert rhythm.interval == 30.0

    rhythm.record_fast_answer(None, 130.0)
    assert rhythm.misses == 1
    assert rhythm.interval == 10.0
    rhythm.record_snapshot_answer(["not", "a", "mapping"], 140.0)
    assert rhythm.misses == 2
    rhythm.record_fast_answer("invalid", 150.0)
    assert rhythm.misses == 3
    assert rhythm.active is False


def test_constants_match_the_agreed_limits():
    assert DEFAULT_INTERVAL_SECONDS == 10.0
    assert MIN_INTERVAL_SECONDS == 10.0
    assert MAX_INTERVAL_SECONDS == 60.0
