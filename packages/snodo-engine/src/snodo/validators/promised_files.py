"""Find files a ticket promises to create that are not in the work folder.

FILE: snodo/validators/promised_files.py

The check is deliberately model-free and read-only: it reads the ticket text,
looks for the forms tickets use to mark a new file beside its path, and checks
whether that file exists under the work folder. Anything ambiguous is left
alone; a missed file is better than stopping a ticket for nothing.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Iterable, List, Tuple

__all__ = ["missing_promised_files"]

_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_LIST_MARKER_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])\s")
_PAREN_NEW_FILE_RE = re.compile(
    r"\(\s*new\s+file\s*(?:,\s*create\s+it\s*)?\)",
    re.IGNORECASE,
)
_CREATE_LINE_RE = re.compile(
    r"^[ \t]*(?:(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?"
    r"(?:\*\*|__)?create(?:\*\*|__)?"
    r"(?:\s+(?:the\s+)?new\s+file)?\s+"
    r"(?P<path>\S+)",
    re.IGNORECASE,
)
_QUOTED_SPAN_RE = re.compile(
    r'"[^"\n]*"'
    r'|“[^”\n]*”'
    r'|‘[^’\n]*’'
    r'|`[^`\n]*`'
    r"|(?<![\w])'[^'\n]*'(?![\w])"
)
_SENTENCE_BREAK_RE = re.compile(r'(?<=[.!?])\s+(?=[A-Z"“‘`])')
_PATH_TOKEN_RE = re.compile(
    r"(?:[\w.-]+/)+[\w.-]+|\b[\w-]+\.[A-Za-z0-9]{2,8}\b"
)
_EXAMPLE_FRAMING_RE = re.compile(
    r"(?:\bfor\s+example\b|\be\.g\.?\b|\bfor\s+instance\b|\bsuch\s+as\b"
    r"|\bas\s+an\s+example\b|\bexamples?\s*:"
    r"|\bexamples?\s+(?:is|are|would\s+be|could\s+be)\b)",
    re.IGNORECASE,
)
_EXAMPLE_INTRO_RE = re.compile(
    r"(?:\bfor\s+example\b|\be\.g\.?\b|\bfor\s+instance\b|\bexamples?\b)\s*:?\s*$",
    re.IGNORECASE,
)
_RETROSPECTIVE_RE = re.compile(
    r"(?:\b(?:earlier|previously|formerly|originally|initially|already|prior"
    r"|last\s+(?:time|run|attempt|round|commit)|previous"
    r"|used\s+to|in\s+the\s+past|so\s+far|to\s+date"
    r"|has\s+been|have\s+been|had\s+been"
    r"|was\s+(?:created|added|written|committed|merged|landed|made|done|present|there)"
    r"|were\s+(?:created|added|written|committed|merged|landed|made|done|present|there)"
    r"|(?:we|i|the\s+(?:coder|agent|developer|author))"
    r"\s+(?:had|created|added|wrote|committed|merged|landed|implemented|introduced)"
    r"|(?:created|added|wrote|written|committed|merged|landed|implemented|introduced))\b)",
    re.IGNORECASE,
)
_INVALID_PATH_CHARS = set('*?[]<>{}"\'`$%:|\\~')
_TRAILING_PUNCTUATION = ".,;:!"
_LEADING_PUNCTUATION = ",;"


def _iter_lines_outside_code_blocks(text: str) -> Iterable[str]:
    """Yield lines that are not inside a fenced Markdown code block."""
    fence: Tuple[str, int] | None = None
    for line in text.splitlines():
        match = _FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = (marker[0], len(marker))
            elif marker[0] == fence[0] and len(marker) >= fence[1]:
                fence = None
            continue
        if fence is None:
            yield line


def _quoted_spans(line: str) -> List[Tuple[int, int]]:
    return [match.span() for match in _QUOTED_SPAN_RE.finditer(line)]


def _inside_quoted(
    start: int,
    end: int,
    spans: List[Tuple[int, int]],
) -> bool:
    return any(start < span_end and end > span_start for span_start, span_end in spans)


def _sentence_around(line: str, start: int, end: int) -> str:
    sentence_start = 0
    sentence_end = len(line)
    for match in _SENTENCE_BREAK_RE.finditer(line):
        if match.end() <= start:
            sentence_start = match.end()
        elif match.start() >= end:
            sentence_end = match.start()
            break
    return line[sentence_start:sentence_end]


def _is_example_sentence(sentence: str) -> bool:
    return bool(_EXAMPLE_FRAMING_RE.search(sentence))


def _is_retrospective_sentence(sentence: str) -> bool:
    return bool(_RETROSPECTIVE_RE.search(sentence))


def _clean_relative_path(raw: str) -> str | None:
    path = raw.lstrip(_LEADING_PUNCTUATION).rstrip(_TRAILING_PUNCTUATION)
    while path.startswith("./"):
        path = path[2:]
    if not path or path.startswith("/") or path.startswith("~"):
        return None
    if any(char in _INVALID_PATH_CHARS for char in path):
        return None
    if "..." in path or "\u2026" in path:
        return None
    parts = path.split("/")
    if any(part in {"", ".", ".."} or part in {"...", "\u2026"} for part in parts):
        return None
    path = posixpath.normpath(path)
    if path in {"", ".", ".."} or path.startswith("../") or path.startswith("/"):
        return None
    if "/" not in path:
        if "." not in path or path.startswith(".") or path.endswith("."):
            return None
    return path


def _promise_is_active(
    line: str,
    path_start: int,
    path_end: int,
    marker_start: int,
    marker_end: int,
    quoted_spans: List[Tuple[int, int]],
) -> bool:
    if _inside_quoted(path_start, path_end, quoted_spans):
        return False
    if _inside_quoted(marker_start, marker_end, quoted_spans):
        return False
    sentence = _sentence_around(line, path_start, marker_end)
    prose = _PATH_TOKEN_RE.sub(" ", sentence)
    if _is_example_sentence(prose) or _is_retrospective_sentence(prose):
        return False
    return True


def _line_candidates(
    line: str,
    *,
    in_example_block: bool,
) -> List[str]:
    stripped = line.strip()
    if not stripped or stripped.startswith(">"):
        return []

    quoted_spans = _quoted_spans(line)
    found: List[str] = []

    if not in_example_block:
        create_match = _CREATE_LINE_RE.match(line)
        if create_match:
            raw_path = create_match.group("path")
            path_start = create_match.start("path")
            path_end = create_match.end("path")
            if _promise_is_active(
                line,
                path_start,
                path_end,
                path_start,
                path_end,
                quoted_spans,
            ):
                cleaned = _clean_relative_path(raw_path)
                if cleaned is not None:
                    found.append(cleaned)

    for marker in _PAREN_NEW_FILE_RE.finditer(line):
        prefix = line[: marker.start()].rstrip()
        token_match = re.search(r"(\S+)$", prefix)
        if token_match is None:
            continue
        raw_path = token_match.group(1)
        path_start = token_match.start(1)
        path_end = token_match.end(1)
        if in_example_block:
            continue
        if not _promise_is_active(
            line,
            path_start,
            path_end,
            marker.start(),
            marker.end(),
            quoted_spans,
        ):
            continue
        cleaned = _clean_relative_path(raw_path)
        if cleaned is not None:
            found.append(cleaned)

    return found


def _promised_paths(ticket_text: str) -> List[str]:
    if not ticket_text:
        return []

    seen: set[str] = set()
    ordered: List[str] = []
    in_example_block = False
    in_indented_code = False
    previous_blank = True

    for line in _iter_lines_outside_code_blocks(ticket_text):
        stripped = line.strip()
        if in_indented_code:
            if not stripped:
                in_indented_code = False
            elif line.startswith("    ") or line.startswith("\t"):
                continue
            else:
                in_indented_code = False

        if not stripped:
            in_example_block = False
            previous_blank = True
            continue

        if (
            previous_blank
            and (line.startswith("    ") or line.startswith("\t"))
            and not _LIST_MARKER_RE.match(line)
        ):
            in_indented_code = True
            previous_blank = False
            continue

        if previous_blank and not stripped.startswith(">"):
            in_example_block = bool(_EXAMPLE_INTRO_RE.search(line))

        for path in _line_candidates(line, in_example_block=in_example_block):
            if path not in seen:
                seen.add(path)
                ordered.append(path)

        previous_blank = False

    return ordered


def missing_promised_files(ticket_text: str, workspace: str | Path) -> List[str]:
    """Return promised new files that do not exist in *workspace*.

    A path is promised when the ticket marks it as a new file beside the path
    -- ``path (new file)`` or ``path (new file, create it)`` -- or starts a
    line or list item with ``Create path`` or ``create the new file path``.
    Examples, quoted text, code blocks, earlier-tense narration, wildcards,
    placeholders, and paths leading out of the folder are ignored.
    """
    root = Path(workspace).resolve()
    missing: List[str] = []

    for relative in _promised_paths(ticket_text):
        candidate = root / relative
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            continue
        if not resolved.is_relative_to(root):
            continue
        if not candidate.is_file():
            missing.append(relative)

    return sorted(missing)


# Common alternative names for the same pure lookup.
find_missing_promised_files = missing_promised_files
promised_files = missing_promised_files
