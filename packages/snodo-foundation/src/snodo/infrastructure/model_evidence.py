"""Plain-language evidence for one model's recent measured behaviour.

FILE: snodo/infrastructure/model_evidence.py

Pure helpers that turn measured numbers into one short ASCII sentence and
lead a candidate description with it.  No file, clock or network access.
"""

from math import floor
from typing import Optional

_MAX_SENTENCE = 220


def _hours(window_hours: float) -> str:
    value = f"{window_hours:g}"
    return f"{value}h"


def _whole_percent(rate: float) -> int:
    return int(floor(rate * 100 + 0.5))


def _nearest_ten(tokens: float) -> int:
    return int(floor(tokens / 10 + 0.5)) * 10


def build_evidence_sentence(
    window_hours: Optional[float],
    calls: Optional[int],
    avg_seconds: Optional[float],
    avg_output_tokens: Optional[float],
    error_rate: Optional[float],
    warn_rate: Optional[float],
    block_rate: Optional[float],
    verdicts: Optional[int],
    checks: Optional[int] = None,
    avg_check_seconds: Optional[float] = None,
    avg_calls_per_check: Optional[float] = None,
    avg_check_output_tokens: Optional[float] = None,
) -> Optional[str]:
    """Return one plain sentence describing measured model evidence.

    Returns ``None`` when there is no window.  Missing values are omitted.
    """
    if window_hours is None or window_hours == 0:
        return None

    window = _hours(window_hours)
    if calls is not None and calls == 0:
        return f"No calls in the last {window}."

    parts: list[str] = []
    if checks is not None and checks > 0:
        parts.append(f"{checks} check" if checks == 1 else f"{checks} checks")
        if avg_check_seconds is not None:
            timing = f"avg {avg_check_seconds:.0f} s per check"
            if avg_calls_per_check is not None:
                timing += f" in {avg_calls_per_check:g} calls"
            parts.append(timing)
        elif avg_calls_per_check is not None:
            parts.append(f"avg {avg_calls_per_check:g} calls per check")
        if avg_check_output_tokens is not None:
            parts.append(f"about {_nearest_ten(avg_check_output_tokens)} output tokens per check")
    elif calls is not None:
        count = int(calls)
        parts.append(f"{count} call" if count == 1 else f"{count} calls")
    if not checks and avg_seconds is not None:
        parts.append(f"avg {avg_seconds:.1f} s")
    if not checks and avg_output_tokens is not None:
        parts.append(f"about {_nearest_ten(avg_output_tokens)} output tokens")
    if error_rate is not None:
        parts.append(f"{_whole_percent(error_rate)}% call errors" if checks else f"{_whole_percent(error_rate)}% errors")

    if verdicts is not None and verdicts >= 10:
        shares: list[str] = []
        if warn_rate is not None:
            shares.append(f"{_whole_percent(warn_rate)}% warn")
        if block_rate is not None:
            shares.append(f"{_whole_percent(block_rate)}% block")
        if shares:
            parts.append(
                f"{' and '.join(shares)} over {int(verdicts)} verdicts"
            )
        else:
            parts.append(f"{int(verdicts)} verdicts")

    if parts:
        sentence = f"Last {window}: {', '.join(parts)}."
    else:
        sentence = f"Last {window}."
    if len(sentence) > _MAX_SENTENCE:
        sentence = sentence[: _MAX_SENTENCE - 1].rstrip() + "."
    return sentence


def compose_description(
    evidence: Optional[str],
    base: Optional[str],
    limit: int = 500,
) -> str:
    """Put *evidence* first, then *base*, trimming *base* to fit *limit*.

    The evidence is always kept whole.  With no evidence the base text is
    returned unchanged; with no base the evidence is returned alone.
    """
    base_text = base or ""
    if not evidence:
        return base_text
    if not base_text:
        return evidence

    budget = limit - len(evidence) - 1
    if budget <= 0:
        return evidence
    if len(base_text) <= budget:
        return f"{evidence} {base_text}"
    trimmed = base_text[:budget].rstrip()
    if not trimmed:
        return evidence
    return f"{evidence} {trimmed}"


def build_load_sentence(in_flight: Optional[int]) -> Optional[str]:
    """Return one plain sentence about in-flight calls, or ``None``.

    Returns ``None`` for missing, negative, boolean or non-integer input.
    """
    if in_flight is None or isinstance(in_flight, bool):
        return None
    if not isinstance(in_flight, int) or in_flight < 0:
        return None
    if in_flight == 0:
        return "Now: no calls in flight."
    if in_flight == 1:
        return "Now: 1 call in flight."
    return f"Now: {in_flight} calls in flight."


def add_load_hint(
    descriptions: Optional[dict[str, str]],
    counts: Optional[dict[str, Optional[int]]],
    limit: int = 500,
) -> dict[str, str]:
    """Return a new description map led by each model's load sentence.

    Models without a usable count keep their description unchanged.  A model
    with a usable count and no description gets the load sentence alone.
    """
    if not isinstance(descriptions, dict):
        result: dict[str, str] = {}
    else:
        result = dict(descriptions)

    if counts is None or not isinstance(counts, dict) or not counts:
        return result

    for model, in_flight in counts.items():
        sentence = build_load_sentence(in_flight)
        if sentence is None:
            continue
        if model in result:
            base = result[model] or None
            result[model] = compose_description(sentence, base, limit)
        else:
            result[model] = sentence
    return result


def recent_validator_evidence(usages, models, hours, now):
    """Aggregate a single plain-usage snapshot overall and by validator id.

    Check grouping and window semantics match model_history; no engine types
    or file access are needed here.
    """
    from collections import defaultdict
    from snodo.infrastructure.model_history import _build_recent_stats

    allowed = set(models)
    cutoff = now - hours * 3600
    groups = defaultdict(lambda: defaultdict(list))
    checks = defaultdict(lambda: defaultdict(list))
    for usage in usages:
        job_checks = defaultdict(list)
        for role, model, success, duration, _inp, out, identifiers, timestamp in usage:
            if not role.startswith("validator:"):
                continue
            if model not in allowed:
                matches = [candidate for candidate in allowed if candidate.endswith("/" + model)]
                if len(matches) != 1:
                    continue
                model = matches[0]
            validator_id = role[len("validator:"):]
            job_checks[(model, validator_id, identifiers)].append((duration, out, timestamp))
            if timestamp is not None and cutoff <= timestamp <= now:
                for key in (None, validator_id):
                    groups[key][model].append((success, duration, out))
        for (model, validator_id, _identifiers), records in job_checks.items():
            if all(ts is not None and cutoff <= ts <= now for _, _, ts in records):
                for key in (None, validator_id):
                    checks[key][model].append(records)
    result = {}
    for key in set(groups) | set(checks) | {None}:
        for model in models:
            groups[key].setdefault(model, [])
        result[key] = {item.model: item for item in _build_recent_stats(groups[key], checks[key])}
    return result
