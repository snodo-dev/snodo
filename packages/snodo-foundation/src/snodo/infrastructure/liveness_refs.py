"""Map live retry and recovery identities back to their plan task id."""

from __future__ import annotations

import re

_SUFFIX = re.compile(r"(?:_fresh_(?:j_)?[0-9a-f]{12}|_fix_[0-9]+)$")


def plan_task_ref(raw: str | None, known: set[str] | None = None) -> str:
    """Strip trailing fresh-start and recovery suffixes from a liveness id.

    A fresh-start retry appends ``_fresh_j_<12 hex>`` or ``_fresh_<12 hex>``,
    and a recovery attempt appends ``_fix_<n>``. Both may repeat in any order.
    When ``known`` contains the raw id, it is already a plan task id.
    """
    if not isinstance(raw, str) or not raw:
        return ""
    try:
        if known is not None and raw in known:
            return raw
        while match := _SUFFIX.search(raw):
            raw = raw[: match.start()]
        return raw
    except TypeError:
        return raw
