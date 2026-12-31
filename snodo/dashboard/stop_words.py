"""The words a stopped task gets on a dashboard.

FILE: snodo/dashboard/stop_words.py

An operator reading a dashboard needs one answer about a stopped task: does
this wait for me, or will a later run of the same task pick it up? The engine
already records the stop's outcome (``halt_type`` on a halt, or the name of an
awaiting audit event), and the dashboard already knows how long ago it
happened. This module turns those two facts into one of three labels.

The texts are screen words only. Nothing here adds a state, status, severity,
halt type or audit event type, and nothing stores or sends them.
"""

from typing import Optional

NEEDS_YOU = "Needs you"
BEING_SORTED_OUT = "Stopped, being sorted out"
NOT_PICKED_UP = "Stopped, not picked up"

#: How long a stop may wait for another run before it is called not picked up.
NOT_PICKED_UP_AFTER_SECONDS = 60 * 60

#: Outcomes that only a person can clear: an escalation awaiting
#: ``snodo authorize``, and a merge conflict, failed merge or unverified merge
#: block. Both the canonical/derived halt words and the audit event names from
#: ``liveness._AWAITING_EVENTS`` are accepted.
_NEEDS_YOU_OUTCOMES = frozenset({
    "escalate",
    "escalated",
    "disagreement_escalated",
    "merge_conflict",
    "merge_conflict_escalated",
    "merge_failed",
    "merge_failed_escalated",
    "unverified_merge_blocked",
})


def stop_label(outcome: Optional[str], seconds_since_stop: Optional[float]) -> str:
    """Return the label for one stopped task.

    ``outcome`` is the halt type (``escalate``, ``blocker``, ``validator_error``,
    ...) or an awaiting audit event name (``disagreement_escalated``,
    ``merge_conflict_escalated``, ...). Anything missing or unknown is treated
    like an ordinary stop. ``seconds_since_stop`` is how long ago the task
    stopped; when it is unknown the stop is still being sorted out rather than
    declared abandoned.
    """
    if isinstance(outcome, str) and outcome.strip().lower() in _NEEDS_YOU_OUTCOMES:
        return NEEDS_YOU
    if seconds_since_stop is not None and seconds_since_stop >= NOT_PICKED_UP_AFTER_SECONDS:
        return NOT_PICKED_UP
    return BEING_SORTED_OUT
