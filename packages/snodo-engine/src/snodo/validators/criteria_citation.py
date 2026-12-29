"""Recognise and annotate the criteria a validator justification cites.

FILE: snodo/validators/criteria_citation.py

A check's message quotes one of its criteria only when the message really
refers to that criterion: an explicit phrase such as "criterion 3" or, where
the message is prose from a judge, a numbered list entry. A bare number in
command output — an exit code, a test count, a line reference — is just a
number.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional, Tuple

from snodo.core.interfaces import ValidatorResult

_CITATION_WORDS = re.compile(
    r'\b(?:criterion|criteria|rule|item)s?\s*'
    r'(?:#?\s*\d+\s*(?:,?\s*(?:and|or)?\s*#?\s*\d+)*)',
    re.IGNORECASE,
)
_LIST_ENTRY_MARKER = re.compile(
    r'(?:\((?P<paren>\d+)\)|(?P<plain>\d+)[.):])'
    r'(?=[ \t]+\S)'
)


def _starts_list_entry(text: str, start: int) -> bool:
    """True when a list marker at *start* begins the text, a line, or a sentence."""
    if start == 0:
        return True
    pos = start
    while pos > 0 and text[pos - 1] in " \t":
        pos -= 1
    if pos == 0:
        return True
    before = text[pos - 1]
    if before == "\n":
        return True
    # A sentence ends in punctuation followed by whitespace; without the
    # whitespace a dot is part of a number such as 1.5.
    return pos < start and before in ".!?"


def _find_cited_occurrences(
    justification: str,
    total_criteria: int,
    *,
    allow_number_fallback: bool = True,
) -> List[Tuple[int, int, int]]:
    """Return ``(start, end, index)`` for each recognised citation in *justification*.

    The spans identify the exact text to annotate with the criterion's own words.
    """
    if not justification or total_criteria <= 0:
        return []

    occurrences: List[Tuple[int, int, int]] = []
    keyword_matches = list(_CITATION_WORDS.finditer(justification))
    if keyword_matches:
        for match in keyword_matches:
            for number in re.finditer(r'\d+', match.group(0)):
                idx = int(number.group(0))
                if 1 <= idx <= total_criteria:
                    occurrences.append((
                        match.start() + number.start(),
                        match.start() + number.end(),
                        idx,
                    ))
        return occurrences

    if not allow_number_fallback:
        return []

    for match in _LIST_ENTRY_MARKER.finditer(justification):
        if not _starts_list_entry(justification, match.start()):
            continue
        idx = int(match.group("paren") or match.group("plain"))
        if 1 <= idx <= total_criteria:
            occurrences.append((match.start(), match.end(), idx))
    return occurrences


def extract_cited_indices(
    justification: str,
    total_criteria: int,
    *,
    allow_number_fallback: bool = True,
) -> List[int]:
    """Find 1-based criteria indices cited in justification text.

    Supports patterns like 'criterion 3', 'criteria 1 and 2', 'criterion #3',
    'rule 2', 'item 1'.  Without such words, only a numbered list entry at the
    start of the text, a line, or a sentence counts.
    """
    occurrences = _find_cited_occurrences(
        justification,
        total_criteria,
        allow_number_fallback=allow_number_fallback,
    )
    return sorted({idx for _, _, idx in occurrences})


def enrich_result_with_criteria(
    result: ValidatorResult,
    criteria: Optional[List[str]],
    *,
    allow_number_fallback: bool = True,
) -> ValidatorResult:
    """Enrich ValidatorResult with legible cited criteria text."""
    if not result or not criteria:
        return result
    if getattr(result, "error", False):
        # An operational error is not a verdict and cites no criterion; the
        # numeric fallback in extract_cited_indices would otherwise turn
        # "after 2 turns" into a fabricated criterion citation.
        return result

    # A command-only check's result is command output: a numbered line in it
    # is a test count or an output item, not a citation of a task criterion.
    if getattr(result, "validator_id", None) == "quality":
        allow_number_fallback = False

    total_criteria = len(criteria)
    occurrences = _find_cited_occurrences(
        result.justification,
        total_criteria,
        allow_number_fallback=allow_number_fallback,
    )
    cited_indices = sorted({idx for _, _, idx in occurrences})
    if not cited_indices:
        return result

    cited_list: List[str] = []
    justification = result.justification
    insertions: List[Tuple[int, str]] = []

    for idx in cited_indices:
        criterion_text = criteria[idx - 1].strip()
        cited_list.append(f"[Criterion {idx}] {criterion_text}")

        excerpt = criterion_text[:100] + "..." if len(criterion_text) > 100 else criterion_text
        if excerpt[:30] not in justification:
            place = next(end for _, end, n in occurrences if n == idx)
            insertions.append((place, f" ('{excerpt}')"))

    for place, text in sorted(insertions, key=lambda item: item[0], reverse=True):
        justification = justification[:place] + text + justification[place:]

    return ValidatorResult(
        validator_id=result.validator_id,
        severity=result.severity,
        justification=justification,
        error=result.error,
        cited_criteria=cited_list,
        examined=getattr(result, "examined", None),
        skipped=getattr(result, "skipped", False),
        reused=getattr(result, "reused", False),
        cache_provenance=getattr(result, "cache_provenance", None),
        cacheable=getattr(result, "cacheable", True),
        read_set=getattr(result, "read_set", None),
        model=getattr(result, "model", None),
    )


def _is_command_only_check(v: Any, cls: Any) -> bool:
    """True for a check backed only by running a command, not judging prose."""
    if getattr(v, "validator_type", None) == "quality":
        return True
    if not isinstance(cls, type):
        return False
    from snodo.validators.llm_validator import LLMValidator

    return not issubclass(cls, LLMValidator)
