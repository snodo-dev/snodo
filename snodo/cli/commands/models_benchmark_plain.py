"""Collect one plain benchmark sample and map it to a table row."""

import sys

from snodo.cli.commands.models_benchmark_aggregate import aggregate_sessions
from snodo.cli.commands.models_benchmark_sessions import SessionSlots, run_sessions

_SESSION_FIELDS = ("sessions", "sessions_ok", "total_tok_per_sec")


def plain_result_row(model: str, result: dict) -> dict:
    """Map a plain benchmark result to a table row."""
    row = {
        "model": model,
        "context_tokens": None,
        "cache": None,
        "time_to_first_token": result.get("time_to_first_token"),
        "decode_tok_per_sec": result.get("decode_tok_per_sec"),
        "overall_tok_per_sec": result.get("overall_tok_per_sec"),
    }
    for field in _SESSION_FIELDS:
        if field in result:
            row[field] = result[field]
    return row


def collect_plain_sample(model, prompt, call, on_row=None, sessions=1, slots=None):
    """Make one plain call or several concurrent sessions.

    Returns ``(results, samples)``. A failed call is recorded as a failed
    sample, reported on stderr, and never raised so one model's failure (or
    one session's failure) cannot stop the rest of the run. With more than one
    session, one aggregated row is reported through ``on_row`` when at least
    one session succeeds; with a single session the behaviour and shapes are
    unchanged.
    """
    if not isinstance(sessions, int) or isinstance(sessions, bool) or sessions < 1:
        raise ValueError(f"sessions must be at least 1, got {sessions!r}")

    if sessions == 1:
        try:
            if slots is not None:
                with slots.slot():
                    result = call(model, prompt)
            else:
                result = call(model, prompt)
        except Exception as exc:
            message = str(exc)
            print(f"Benchmark call failed: {message}", file=sys.stderr)
            return [], [{"run": 1, "ok": False, "error": message}]
        if on_row is not None:
            on_row(plain_result_row(model, result))
        return [result], [{"run": 1, "ok": True, **result}]

    if slots is None:
        slots = SessionSlots(sessions)

    outcomes = run_sessions(slots, sessions, lambda session: call(model, prompt))
    results = []
    samples = []
    for session, outcome in enumerate(outcomes, start=1):
        if outcome.ok:
            result = outcome.value
            results.append(result)
            samples.append(
                {
                    "run": 1,
                    "ok": True,
                    **result,
                    "session": session,
                    "sessions": sessions,
                }
            )
        else:
            message = outcome.error if outcome.error is not None else ""
            print(
                f"Benchmark call failed for session {session}: {message}",
                file=sys.stderr,
            )
            samples.append(
                {
                    "run": 1,
                    "ok": False,
                    "error": message,
                    "session": session,
                    "sessions": sessions,
                }
            )

    aggregated = aggregate_sessions(results, sessions)
    if aggregated is not None and on_row is not None:
        on_row(plain_result_row(model, aggregated))
    return results, samples
