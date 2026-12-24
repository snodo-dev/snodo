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
    if calls is not None:
        count = int(calls)
        parts.append(f"{count} call" if count == 1 else f"{count} calls")
    if avg_seconds is not None:
        parts.append(f"avg {avg_seconds:.1f} s")
    if avg_output_tokens is not None:
        parts.append(f"about {_nearest_ten(avg_output_tokens)} output tokens")
    if error_rate is not None:
        parts.append(f"{_whole_percent(error_rate)}% errors")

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
