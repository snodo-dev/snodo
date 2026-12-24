"""Concurrency limiter and ordered runner for benchmark sessions.

Benchmark calls are synchronous streaming calls, so sessions can run in
threads. The limiter is shared across callers so that one model running
several sessions and, later, several models running sessions all obey the same
limit. This module never prints: workers run while the command wraps stdout.
"""

from __future__ import annotations

import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

MIN_LIMIT = 1
MAX_LIMIT = 10


@dataclass(frozen=True)
class SessionOutcome:
    """The result of one session: a value on success, an error message on failure."""

    ok: bool
    value: Any = None
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.ok


class SessionSlots:
    """A FIFO concurrency limiter with a fixed number of slots.

    Waiters are served in the order they arrive, so a session that asks for a
    slot first gets the next free one. Instances are safe to share between
    threads and between separate ``run_sessions`` callers.
    """

    def __init__(self, limit: int) -> None:
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not MIN_LIMIT <= limit <= MAX_LIMIT
        ):
            raise ValueError(
                f"limit must be between {MIN_LIMIT} and {MAX_LIMIT}, got {limit!r}"
            )
        self._limit = limit
        self._in_flight = 0
        self._next_ticket = 0
        self._waiting: deque[int] = deque()
        self._condition = threading.Condition()

    @property
    def limit(self) -> int:
        return self._limit

    @contextmanager
    def slot(self) -> Iterator[None]:
        """Hold one slot for the duration of the block, waiting if none is free."""
        with self._condition:
            ticket = self._next_ticket
            self._next_ticket += 1
            self._waiting.append(ticket)
            while self._in_flight >= self._limit or self._waiting[0] != ticket:
                self._condition.wait()
            self._waiting.popleft()
            self._in_flight += 1
        try:
            yield
        finally:
            with self._condition:
                self._in_flight -= 1
                self._condition.notify_all()


def _run_one(
    slots: SessionSlots,
    session: int,
    call: Callable[[int], Any],
    order_condition: threading.Condition,
    order_state: dict[str, int],
) -> SessionOutcome:
    with order_condition:
        while session != order_state["next"]:
            order_condition.wait()
    with slots.slot():
        with order_condition:
            order_state["next"] += 1
            order_condition.notify_all()
        try:
            return SessionOutcome(ok=True, value=call(session))
        except Exception as exc:  # one failed session never stops the others
            message = str(exc) or exc.__class__.__name__
            return SessionOutcome(ok=False, error=message)


def run_sessions(
    slots: SessionSlots,
    count: int,
    call: Callable[[int], Any],
) -> list[SessionOutcome]:
    """Run ``call(1)`` through ``call(count)`` concurrently under ``slots``.

    Outcomes are returned in session order regardless of finish order. An
    ``Exception`` from ``call`` becomes a failed outcome for that session and
    leaves the others running.
    """
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise ValueError(f"count must be at least 1, got {count!r}")

    outcomes: list[SessionOutcome | None] = [None] * count
    order_condition = threading.Condition()
    order_state = {"next": 1}

    def _worker(session: int) -> None:
        outcomes[session - 1] = _run_one(
            slots, session, call, order_condition, order_state
        )

    workers = min(count, slots.limit)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_worker, session) for session in range(1, count + 1)]
        for future in futures:
            future.result()

    return [outcome for outcome in outcomes if outcome is not None]
