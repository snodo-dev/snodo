"""Timer rules for fast reports while Now is open (ADR 081).

One instance holds the rules for one session. Time is supplied by the caller:
this module reads no clock, sends nothing, starts no thread and reads no
setting. It only decides whether a fast report is due and when the next one
should go out.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

DEFAULT_INTERVAL_SECONDS = 10.0
MIN_INTERVAL_SECONDS = 10.0
MAX_INTERVAL_SECONDS = 60.0
STOP_AFTER_MISSES = 3


def _now_flag(answer: Any) -> bool:
    """Return True only when *answer* explicitly carries ``now: true``."""
    if not isinstance(answer, Mapping):
        return False
    return answer.get("now") is True


def _interval_from(answer: Any) -> float | None:
    """Return the clamped interval from *answer*, or None to keep the old one.

    A missing field resets to the default. A present but non-numeric field is
    ignored; booleans are not numbers here. A number outside the allowed range
    is clamped to the nearest bound.
    """
    if not isinstance(answer, Mapping) or "every_seconds" not in answer:
        return DEFAULT_INTERVAL_SECONDS
    value = answer.get("every_seconds")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    seconds = float(value)
    if math.isnan(seconds):
        return None
    if seconds <= MIN_INTERVAL_SECONDS:
        return MIN_INTERVAL_SECONDS
    if seconds >= MAX_INTERVAL_SECONDS:
        return MAX_INTERVAL_SECONDS
    return seconds


class NowRhythm:
    """Whether fast reports are on, when the next is due, and when they stop."""

    def __init__(self) -> None:
        self._active = False
        self._stopped_for_good = False
        self._misses = 0
        self._interval = DEFAULT_INTERVAL_SECONDS
        self._next_due_at: float | None = None

    @property
    def active(self) -> bool:
        """Whether fast reports are currently on."""
        return self._active

    @property
    def stopped_for_good(self) -> bool:
        """Whether a 400 or 404 stopped fast reports for this session."""
        return self._stopped_for_good

    @property
    def interval(self) -> float:
        """The current interval between fast reports, in seconds."""
        return self._interval

    @property
    def misses(self) -> int:
        """Answers in a row without ``now: true``, shared by both report kinds."""
        return self._misses

    def record_snapshot_answer(
        self, answer: Any, at: float, *, running: bool = True,
    ) -> None:
        """Apply the cloud's answer to an ordinary liveness snapshot."""
        if self._stopped_for_good:
            return
        interval = _interval_from(answer)
        if interval is not None:
            self._interval = interval
        if _now_flag(answer):
            self._active = True
            self._misses = 0
            # A snapshot answer with now open asks for a fast report right away.
            self._next_due_at = float(at)
            return
        self._count_miss()
        if not self._active:
            return
        if self._misses >= STOP_AFTER_MISSES:
            self._stop()
            return
        self._next_due_at = float(at) + self._interval

    def record_fast_answer(
        self,
        answer: Any,
        at: float,
        *,
        status: int = 200,
        running: bool = True,
    ) -> None:
        """Apply the cloud's answer to one fast report sent at *at*."""
        if self._stopped_for_good:
            return
        if status in (400, 404):
            self._stop_for_good()
            return
        if status == 429:
            # A throttled fast report changes nothing; the next one keeps its time.
            if not running:
                self._stop()
            elif self._active:
                self._next_due_at = float(at) + self._interval
            return
        if not 200 <= status < 300:
            self.record_fast_failure(at, running=running)
            return
        if not running:
            self._stop()
            return
        interval = _interval_from(answer)
        if interval is not None:
            self._interval = interval
        if _now_flag(answer):
            self._active = True
            self._misses = 0
        else:
            self._count_miss()
            if self._misses >= STOP_AFTER_MISSES:
                self._stop()
                return
        self._active = True
        self._next_due_at = float(at) + self._interval

    def record_fast_failure(self, at: float, *, running: bool = True) -> None:
        """Count a failed fast report as an answer without the flag."""
        if self._stopped_for_good:
            return
        self._count_miss()
        if not running:
            self._stop()
            return
        if not self._active:
            return
        if self._misses >= STOP_AFTER_MISSES:
            self._stop()
            return
        self._next_due_at = float(at) + self._interval

    def is_due(self, at: float, *, running: bool = True) -> bool:
        """Return whether a fast report is due at *at*.

        While nothing runs any more, one last report is due immediately.
        """
        if not self._active or self._stopped_for_good:
            return False
        if not running:
            return True
        if self._next_due_at is None:
            return False
        return float(at) >= self._next_due_at

    def seconds_until_next(self, at: float, *, running: bool = True) -> float | None:
        """Return seconds until the next fast report is due, or None when off."""
        if not self._active or self._stopped_for_good:
            return None
        if not running:
            return 0.0
        if self._next_due_at is None:
            return None
        return max(0.0, self._next_due_at - float(at))

    def _count_miss(self) -> None:
        if self._misses < STOP_AFTER_MISSES:
            self._misses += 1

    def _stop(self) -> None:
        self._active = False
        self._next_due_at = None

    def _stop_for_good(self) -> None:
        self._stopped_for_good = True
        self._stop()
