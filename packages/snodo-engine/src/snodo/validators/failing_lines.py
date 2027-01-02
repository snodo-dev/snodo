"""Find the lines naming failing tests and bound a failed command's output.

Pytest prints one ``FAILED`` node id per failure, which is easy to spot. Other
test tools print their failures in their own formats; without recognising them
a long output was shortened to its tail and the failing test names disappeared.
This module keeps those lines first, strips colour codes, and reports how many
failing tests did not fit the caller's character limit.
"""

from __future__ import annotations

import re
from typing import Sequence

DEFAULT_TAIL_CHARS = 1500
_FAILURE_BUDGET_CHARS = 1200

_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)

# A summary line that only counts results is not a failing test name, even
# when it says "failed" (or Maven appends "<<< FAILURE!" to it).
_SUMMARY_COUNT_RE = re.compile(
    r"^\s*(?:\[[A-Z]+\]\s*)?"
    r"(?:Tests?|Test Files?|Test Suites?|Snapshots?|Examples?)\b"
    r".*(?:\b\d+\s+(?:failed|failures?)\b|\b(?:failures?|failed)\s*[:=]\s*\d+)",
    re.IGNORECASE,
)

_FAILING_TEST_PATTERNS = (
    # Vitest/jest file failure and per-test failure markers.
    re.compile(r"^\s*FAIL\s+\S"),
    re.compile(r"^\s*(?:●\s+(?!Console\b)|×|✕|✗|✖|✘)\s*\S"),
    # TAP, including node --test's TAP reporter. Directives are checked below.
    re.compile(r"^\s*not ok\b"),
    # Mocha, RSpec and PHPUnit numbered failure headings.
    re.compile(r"^\s*\d+\)\s+\S"),
    # Go test.
    re.compile(r"^\s*---\s+FAIL:"),
    # Cargo test.
    re.compile(r"^\s*test\s+\S+\s+\.\.\.\s+FAILED\b"),
    re.compile(r"^\s*-{2,}\s+\S+\s+stdout\s+-{2,}\s*$"),
    # Maven Surefire / Failsafe.
    re.compile(r"^\s*(?:\[ERROR\]\s+)?.*<<<\s*(?:FAILURE|ERROR)!"),
    # Gradle JUnit.
    re.compile(r"^\s*(?:[\w.$]+(?:\s*>\s*))+\S.*\sFAILED\s*$"),
    # dotnet test.
    re.compile(r"^\s*Failed\s+\S.*\s\[[^\]]+\]\s*$"),
    # RSpec's failed-examples list.
    re.compile(r"^\s*rspec\s+\S+\s+#\s+\S"),
    # Pytest's own failure node ids (kept here too for standalone use/counting).
    re.compile(r"^\s*FAILED\s+\S"),
)

# Lines that explain why a failure happened.  Pytest-style exceptions are
# already covered by the caller's legacy error patterns; these cover the other
# runners' assertion wording.
_EXTRA_REASON_PATTERNS = (
    re.compile(r"^\s*Failed asserting that\b", re.IGNORECASE),
    re.compile(r"^\s*Assert\.\w+\([^)]*\)\s+Failure\b"),
    re.compile(r"^\s*Failure/Error:"),
    re.compile(r"^\s*(?:Expected|Received):\s*\S"),
    re.compile(r"^\s*expected:\s*\S"),
    re.compile(r"^\s*got:\s*\S"),
    re.compile(r"^\s*\S+_test\.go:\d+:\s+\S"),
    re.compile(r"^\s*expect\(.*\)\.\w+"),
    re.compile(r"^\s*thread '[^']*' panicked at\b"),
    re.compile(r"^\s*assertion\b[^\n]*\bfailed\b", re.IGNORECASE),
)

_TAP_DIRECTIVE_RE = re.compile(r"#\s*(?:SKIP|TODO)\b", re.IGNORECASE)
_NUMBERED_FAILURE_HEADER_RE = re.compile(r"^\s*\d+\)\s+\S")
_REASON_START_RE = re.compile(
    r"^\s*(?:Error|AssertionError|Assertion|AssertionFailedError|\w+Error)\s*:"
)


def strip_color_codes(text: str) -> str:
    """Remove terminal colour/control escape sequences from *text*."""
    return _ANSI_ESCAPE_RE.sub("", text)


def is_failing_test_line(line: str) -> bool:
    """Return True when *line* names a failing test rather than only counting."""
    text = strip_color_codes(line)
    if not text.strip():
        return False
    if _SUMMARY_COUNT_RE.match(text):
        return False
    stripped = text.lstrip()
    if stripped.lower().startswith("not ok") and _TAP_DIRECTIVE_RE.search(text):
        return False
    return any(pattern.match(text) for pattern in _FAILING_TEST_PATTERNS)


def is_failure_reason_line(line: str) -> bool:
    """Return True when *line* states why a test failed."""
    text = strip_color_codes(line)
    return any(pattern.match(text) for pattern in _EXTRA_REASON_PATTERNS)


def failing_test_line_indices(lines: Sequence[str]) -> set[int]:
    """Return indices of lines naming failing tests, including mocha detail blocks."""
    indices = {index for index, line in enumerate(lines) if is_failing_test_line(line)}
    for index in sorted(indices):
        text = strip_color_codes(lines[index])
        if not _NUMBERED_FAILURE_HEADER_RE.match(text):
            continue
        base_indent = len(text) - len(text.lstrip())
        inspected = 0
        following = index + 1
        while following < len(lines) and inspected < 4:
            candidate = strip_color_codes(lines[following])
            if not candidate.strip():
                break
            indent = len(candidate) - len(candidate.lstrip())
            if indent <= base_indent:
                break
            if (
                is_failure_reason_line(candidate)
                or _REASON_START_RE.match(candidate)
                or "panicked at" in candidate
            ):
                break
            indices.add(following)
            inspected += 1
            if candidate.rstrip().endswith(":"):
                break
            following += 1
    return indices


def _left_out_marker(count: int) -> str:
    noun = "test" if count == 1 else "tests"
    return f"... and {count} more failing {noun} left out"


def _matches_any(line: str, patterns: Sequence[re.Pattern[str]]) -> bool:
    return any(pattern.match(line) for pattern in patterns)



_PYTEST_COUNT_RE = re.compile(r"^\s*=+\s+.*\b\d+\s+failed\b.*=+\s*$", re.IGNORECASE)
_LOCATION_RE = re.compile(r"^\s*(?:❯|at\s+|(?:[\w./-]+\.(?:py|[cm]?[jt]sx?):\d+))")


def _shorten_known_output(
    lines: Sequence[str],
    failing_indices: set[int],
    limit: int,
    failure_patterns: Sequence[re.Pattern[str]],
    error_patterns: Sequence[re.Pattern[str]],
) -> str:
    """Rank names, runner summaries and nearby diagnostics above generic errors."""
    names: list[str] = []
    details: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()

    def add(target: list[str], line: str) -> None:
        key = line.strip()
        if key and key not in seen:
            seen.add(key)
            target.append(line)

    for index in sorted(failing_indices):
        add(names, lines[index])

    # Reasons in the immediately following block belong to the named failure.
    related: set[int] = set()
    for index in sorted(failing_indices):
        for following in range(index + 1, min(len(lines), index + 9)):
            line = lines[following]
            if following in failing_indices or not line.strip():
                break
            if (is_failure_reason_line(line) or _REASON_START_RE.match(line)
                    or _LOCATION_RE.match(line) or re.match(r"^E\s+\S", line)):
                related.add(following)

    # Pytest prints traceback blocks before its final FAILED node-id list.
    pytest_names = {
        line.strip().split()[1].split("::")[-1].split("[")[0]
        for line in names if line.strip().startswith("FAILED ")
    }
    in_pytest_block = False
    for index, line in enumerate(lines):
        heading = re.match(r"^_+\s+(.+?)\s+_+\s*$", line)
        if heading:
            in_pytest_block = any(name in heading.group(1) for name in pytest_names)
        elif in_pytest_block and (
            re.match(r"^E\s+\S", line) or _LOCATION_RE.match(line)
        ):
            related.add(index)

    for index, line in enumerate(lines):
        if index not in failing_indices and (
            _SUMMARY_COUNT_RE.match(line) or _PYTEST_COUNT_RE.match(line) or index in related
        ):
            add(details, line)
    for index, line in enumerate(lines):
        if index not in failing_indices and (
            _matches_any(line, error_patterns) or is_failure_reason_line(line)
            or _matches_any(line, failure_patterns)
        ):
            add(errors, line)

    budget = max(0, min(_FAILURE_BUDGET_CHARS, limit - 1))
    kept: list[str] = []
    omitted = 0
    for index, line in enumerate(names):
        used = sum(map(len, kept)) + len(kept)
        if used + len(line) > budget:
            omitted = len(names) - index
            break
        kept.append(line)
    if omitted:
        while kept and len("\n".join([*kept, _left_out_marker(omitted)])) > budget:
            kept.pop()
            omitted += 1
        kept.append(_left_out_marker(omitted)[:budget])
    # The failure-name budget leaves room in the overall excerpt for useful
    # diagnostics, even when some names had to be omitted.
    detail_budget = limit if omitted else budget
    for line in details + errors:
        if len("\n".join([*kept, line])) > detail_budget:
            break
        kept.append(line)

    failure_text = "\n".join(kept)
    remaining = limit - len(failure_text) - 1
    context_lines: list[str] = []
    for line in reversed(lines):
        key = line.strip()
        if key and key not in seen:
            context_lines.append(line)
            seen.add(key)
    context = "\n".join(reversed(context_lines))
    if remaining > 0 and context:
        if len(context) > remaining:
            context = ("...\n" + context[-(remaining - 4):]) if remaining > 4 else context[-remaining:]
        return f"{failure_text}\n{context}"
    return failure_text


def shorten_output(
    stdout: str,
    stderr: str,
    *,
    limit: int = DEFAULT_TAIL_CHARS,
    failure_patterns: Sequence[re.Pattern[str]] = (),
    error_patterns: Sequence[re.Pattern[str]] = (),
) -> str:
    """Keep diagnostic failure lines before a bounded end-of-output tail."""
    combined = strip_color_codes(f"{stdout or ''}\n{stderr or ''}").strip()
    if not combined:
        return "(no output)"
    if len(combined) <= limit:
        return combined
    lines = combined.splitlines()

    # Preserve legacy ordering when no recognized test name is present.
    failing_indices = failing_test_line_indices(lines)
    if failing_indices:
        return _shorten_known_output(lines, failing_indices, limit, failure_patterns, error_patterns)

    error_lines: list[str] = []
    failure_lines: list[tuple[str, bool]] = []
    seen_keys: set[str] = set()
    for index, line in enumerate(lines):
        key = line.strip()
        if key in seen_keys:
            continue
        if _matches_any(line, error_patterns) or is_failure_reason_line(line):
            error_lines.append(line)
            seen_keys.add(key)
            continue
        legacy_failure = _matches_any(line, failure_patterns)
        new_failure = index in failing_indices
        if legacy_failure or new_failure:
            failure_lines.append((line, new_failure or line.strip().startswith("FAILED ")))
            seen_keys.add(key)

    failures = [(line, False) for line in error_lines] + failure_lines
    if failures:
        failure_budget = min(_FAILURE_BUDGET_CHARS, limit - 1)
        kept: list[tuple[str, bool]] = []
        used = 0
        overflow_index = len(failures)
        for index, (line, is_test) in enumerate(failures):
            separator = 1 if kept else 0
            if used + separator + len(line) > failure_budget:
                if not kept:
                    kept.append((line[:failure_budget], is_test))
                    overflow_index = index + 1
                else:
                    overflow_index = index
                break
            kept.append((line, is_test))
            used += separator + len(line)

        leftover = failures[overflow_index:]
        left_out_tests = sum(1 for _, is_test in leftover if is_test)
        if left_out_tests:
            while kept:
                marker = _left_out_marker(left_out_tests)
                used = sum(len(item) for item, _ in kept) + max(0, len(kept) - 1)
                if used + 1 + len(marker) <= failure_budget:
                    break
                _, removed_test = kept.pop()
                if removed_test:
                    left_out_tests += 1
            marker = _left_out_marker(left_out_tests)
            used = sum(len(item) for item, _ in kept) + max(0, len(kept) - 1)
            if used + (1 if kept else 0) + len(marker) > failure_budget:
                marker = marker[:failure_budget]
            kept.append((marker, False))

        failure_text = "\n".join(line for line, _ in kept)
        remaining = limit - len(failure_text) - 1
        context_lines: list[str] = []
        context_seen = set(seen_keys)
        for line in reversed(lines):
            key = line.strip()
            if key not in context_seen:
                context_lines.append(line)
                context_seen.add(key)
        context = "\n".join(reversed(context_lines))
        if remaining > 0 and context:
            if len(context) > remaining:
                marker = "...\n"
                context = marker + context[-max(0, remaining - len(marker)):]
            return f"{failure_text}\n{context}"
        return failure_text

    marker = "...\n"
    return marker + combined[-(limit - len(marker)):]
