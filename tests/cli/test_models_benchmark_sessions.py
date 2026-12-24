"""Tests for concurrent benchmark session slots and ordered outcomes."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from snodo.cli.commands.models_benchmark_sessions import (
    SessionOutcome,
    SessionSlots,
    run_sessions,
)


def test_outcomes_come_back_in_session_order_whatever_finishes_first():
    first_finished = threading.Event()

    def call(session: int) -> str:
        if session == 1:
            # The first session waits for the fifth to finish first.
            first_finished.wait(timeout=5)
            return "one"
        if session == 5:
            result = "five"
            first_finished.set()
            return result
        if session == 3:
            time.sleep(0.05)
        return f"session-{session}"

    slots = SessionSlots(5)
    outcomes = run_sessions(slots, 5, call)

    assert [o.ok for o in outcomes] == [True] * 5
    assert [o.value for o in outcomes] == [
        "one",
        "session-2",
        "session-3",
        "session-4",
        "five",
    ]
    assert all(isinstance(o, SessionOutcome) for o in outcomes)


def test_failing_session_becomes_failed_outcome_and_others_succeed():
    def call(session: int) -> int:
        if session == 2:
            raise RuntimeError("provider exploded")
        return session * 10

    outcomes = run_sessions(SessionSlots(3), 4, call)

    assert [o.ok for o in outcomes] == [True, False, True, True]
    assert [o.value for o in outcomes] == [10, None, 30, 40]
    assert outcomes[1].error == "provider exploded"


def test_in_flight_never_exceeds_limit_with_five_sessions():
    state = {"in_flight": 0, "max": 0}
    lock = threading.Lock()

    def call(session: int) -> int:
        with lock:
            state["in_flight"] += 1
            state["max"] = max(state["max"], state["in_flight"])
        time.sleep(0.03)
        with lock:
            state["in_flight"] -= 1
        return session

    outcomes = run_sessions(SessionSlots(2), 5, call)

    assert all(o.ok for o in outcomes)
    assert [o.value for o in outcomes] == [1, 2, 3, 4, 5]
    assert state["max"] <= 2
    assert state["max"] == 2


def test_two_callers_sharing_slots_never_exceed_limit():
    slots = SessionSlots(2)
    state = {"in_flight": 0, "max": 0}
    lock = threading.Lock()

    def call(session: int) -> int:
        with lock:
            state["in_flight"] += 1
            state["max"] = max(state["max"], state["in_flight"])
        time.sleep(0.02)
        with lock:
            state["in_flight"] -= 1
        return session

    with ThreadPoolExecutor(max_workers=2) as executor:
        a = executor.submit(run_sessions, slots, 4, call)
        b = executor.submit(run_sessions, slots, 4, call)
        outcomes_a = a.result()
        outcomes_b = b.result()

    assert [o.value for o in outcomes_a] == [1, 2, 3, 4]
    assert [o.value for o in outcomes_b] == [1, 2, 3, 4]
    assert state["max"] <= 2


@pytest.mark.parametrize("limit", [0, -1, 11, 100])
def test_limit_outside_range_is_rejected(limit):
    with pytest.raises(ValueError):
        SessionSlots(limit)


@pytest.mark.parametrize("limit", [1, 10])
def test_limit_bounds_accepted(limit):
    assert SessionSlots(limit).limit == limit


@pytest.mark.parametrize("count", [0, -1, -5])
def test_count_below_one_is_rejected(count):
    with pytest.raises(ValueError):
        run_sessions(SessionSlots(2), count, lambda session: session)


def test_limit_larger_than_count_runs_all_sessions_at_once():
    count = 4
    slots = SessionSlots(10)
    barrier = threading.Barrier(count, timeout=5)

    def call(session: int) -> int:
        barrier.wait()
        return session

    outcomes = run_sessions(slots, count, call)

    assert all(o.ok for o in outcomes)
    assert [o.value for o in outcomes] == [1, 2, 3, 4]
