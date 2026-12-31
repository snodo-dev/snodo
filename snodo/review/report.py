"""Write the report of a review by several models as Markdown or as data.

FILE: snodo/review/report.py

The report is a pure function of what the models answered, the groups that
``snodo.review.agreement`` found and, when known, the question that was asked.
It writes no file and keeps no state.  The Markdown fits in a GitHub comment:
groups that do not fit are left out from the end, and a sentence says how many
are missing.  The data form always carries every group.

Text from a model or from a pull request is put into the page as plain text.
Newlines are folded, HTML characters are escaped, and pipes, code fences and
mentions of people cannot change the layout or call anyone.  The report says
that a review is advice and does not block; it has no verdict word and no
grade, and it never guesses a cost that the provider did not report.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from snodo.review.findings import Finding, parse_answer
from snodo.review.question import REVIEW_MAX_STEPS

MAX_COMMENT_CHARS = 65_536
SCHEMA = "snodo.review.v1"
ADVICE_NOTE = "This review is advice and does not block."

_TILDE_FENCE_RE = re.compile(r"~{3,}")
_TICK_RE = re.compile(r"`+")


def _clean(value: Any) -> str:
    """Make untrusted text safe to put in one line of Markdown."""
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"[\x00-\x1f\x7f\s]+", " ", text).strip()
    text = text.replace("|", "\\|")
    text = _TICK_RE.sub(lambda match: "\\`" * len(match.group(0)), text)
    text = _TILDE_FENCE_RE.sub(
        lambda match: "\\~" * len(match.group(0)), text
    )
    # A zero-width space after @ keeps the visible word but breaks a mention.
    text = text.replace("@", "@\u200b")
    return text


def _as_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _as_float(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number) or number < 0:
        return 0.0
    return number


def _read_cost(value: Any) -> float | None:
    """Return a reported cost above zero, or None when it was not reported."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number) or number <= 0:
            return None
        return number
    if isinstance(value, str):
        text = value.strip().replace("$", "").replace(",", "")
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        if not math.isfinite(number) or number <= 0:
            return None
        return number
    return None


def _field(value: Any, *names: str) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return None
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return None


def _coerce_finding(value: Any) -> Finding | None:
    if isinstance(value, Finding):
        return value
    file_name = _field(value, "file", "path", "filename")
    wrong = _field(value, "wrong", "problem", "what_is_wrong", "issue", "message")
    effect = _field(value, "effect", "impact", "consequence", "what_happens")
    if file_name is None and wrong is None and effect is None:
        return None
    return Finding(
        file=file_name,
        line=_field(value, "line", "line_number"),
        wrong=wrong,
        effect=effect,
    )


def _findings(value: Any) -> tuple[Finding, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = parse_answer(value)
    if isinstance(value, Mapping):
        if "findings" in value:
            value = value["findings"]
        else:
            single = _coerce_finding(value)
            return (single,) if single is not None else ()
    if isinstance(value, Finding):
        return (value,)
    if hasattr(value, "findings") and not isinstance(value, (list, tuple, str, bytes)):
        inner = value.findings
        if inner is not value:
            return _findings(inner)
    if isinstance(value, (str, bytes)) or not hasattr(value, "__iter__"):
        return ()
    found: list[Finding] = []
    for item in value:
        finding = _coerce_finding(item)
        if finding is not None:
            found.append(finding)
    return tuple(found)


@dataclass(frozen=True)
class _Answer:
    model: str
    findings: tuple[Finding, ...] = ()
    error: str | None = None
    readable: bool = True
    text: str = ""
    reason: str = ""
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    tokens: int = 0
    cost: float | None = None

    @property
    def failed(self) -> bool:
        return self.error is not None

    @property
    def looked(self) -> bool:
        return not self.failed

    @property
    def unreadable(self) -> bool:
        return self.looked and not self.readable

    @property
    def why(self) -> str:
        return self.error or self.reason or "no answer"


def _answer_from_item(item: Any, model_hint: str = "") -> _Answer:
    if isinstance(item, str) or isinstance(item, (list, tuple)) and not hasattr(item, "model"):
        raw_answer = parse_answer(item) if isinstance(item, str) else item
        model = model_hint
        error = None
        answer_obj = raw_answer
    else:
        model = str(_field(item, "model", "name", "agent", "model_name") or model_hint)
        answer_obj = _field(item, "answer", "findings", "parsed")
        if answer_obj is None:
            answer_obj = _field(item, "result", "text")
        error_value = _field(item, "error")
        error = None if not error_value else str(error_value)

    if answer_obj is None:
        answer_obj = ""
    if isinstance(answer_obj, str):
        answer_obj = parse_answer(answer_obj)
    findings = _findings(answer_obj)
    readable_value = _field(answer_obj, "readable")
    if readable_value is None:
        readable_value = _field(item, "readable")
    if readable_value is None:
        readable = True
    else:
        readable = bool(readable_value)
    if error is not None:
        readable = False
    text_value = _field(answer_obj, "text")
    if text_value is None:
        text_value = _field(item, "text")
    text = "" if text_value is None else str(text_value)
    reason_value = _field(answer_obj, "reason")
    if reason_value is None:
        reason_value = _field(item, "reason")
    reason = "" if reason_value is None else str(reason_value)
    if not reason and error is not None:
        reason = error

    input_tokens = _as_int(
        _field(item, "input_tokens", "prompt_tokens") or 0
    )
    output_tokens = _as_int(
        _field(item, "output_tokens", "completion_tokens") or 0
    )
    tokens_value = _field(item, "tokens", "total_tokens")
    if tokens_value is None:
        tokens = input_tokens + output_tokens
    else:
        tokens = _as_int(tokens_value)
        if tokens == 0 and (input_tokens or output_tokens):
            tokens = input_tokens + output_tokens
    seconds = _as_float(_field(item, "seconds", "elapsed", "duration", "time"))
    cost = _read_cost(_field(item, "cost_usd", "cost", "total_cost"))
    return _Answer(
        model=model,
        findings=findings,
        error=error,
        readable=readable,
        text=text,
        reason=reason,
        seconds=seconds,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        tokens=tokens,
        cost=cost,
    )


def _collect_answers(value: Any) -> list[_Answer]:
    if value is None:
        return []
    if isinstance(value, Mapping):
        if "answers" in value and isinstance(value["answers"], (list, tuple)):
            return _collect_answers(value["answers"])
        looks_like_one = any(
            key in value
            for key in ("model", "findings", "answer", "text", "error", "readable")
        )
        if looks_like_one:
            return [_answer_from_item(value)]
        return [_answer_from_item(item, str(model)) for model, item in value.items()]
    if hasattr(value, "answers") and not isinstance(value, (list, tuple, str, bytes)):
        return _collect_answers(value.answers)
    if isinstance(value, (str, bytes)):
        return [_answer_from_item(value)]
    try:
        items = list(value)
    except TypeError:
        return [_answer_from_item(value)]
    if items and all(
        isinstance(item, (tuple, list)) and len(item) == 2 for item in items
    ):
        return [
            _answer_from_item(pair[1], str(pair[0]))
            for pair in items
        ]
    return [_answer_from_item(item) for item in items]


@dataclass(frozen=True)
class _Entry:
    model: str
    finding: Finding


@dataclass(frozen=True)
class _Group:
    entries: tuple[_Entry, ...] = field(default_factory=tuple)

    @property
    def models(self) -> tuple[str, ...]:
        seen: list[str] = []
        for entry in self.entries:
            if entry.model not in seen:
                seen.append(entry.model)
        return tuple(seen)

    @property
    def model_count(self) -> int:
        return len(self.models)

    @property
    def primary(self) -> Finding:
        return self.entries[0].finding


def _entries_from_group(value: Any) -> tuple[_Entry, ...]:
    if isinstance(value, _Group):
        return value.entries
    entries = _field(value, "entries")
    if entries is None:
        entries = _field(value, "findings")
    if entries is None:
        entries = value
    result: list[_Entry] = []
    if isinstance(entries, (str, bytes)):
        return ()
    try:
        items = list(entries)
    except TypeError:
        return ()
    for item in items:
        if isinstance(item, _Entry):
            result.append(item)
            continue
        entry_model = _field(item, "model", "agent", "name")
        finding_value = _field(item, "finding")
        if finding_value is None:
            finding_value = item
        finding = _coerce_finding(finding_value)
        if finding is not None:
            result.append(
                _Entry("" if entry_model is None else str(entry_model), finding)
            )
    return tuple(result)


def _collect_groups(value: Any) -> list[_Group]:
    if value is None:
        return []
    raw_groups = _field(value, "groups")
    if raw_groups is None:
        raw_groups = value
    if raw_groups is value and not isinstance(value, (list, tuple)):
        entries = _entries_from_group(value)
        return [_Group(entries)] if entries else []
    groups: list[_Group] = []
    try:
        items = list(raw_groups)
    except TypeError:
        return []
    for item in items:
        entries = _entries_from_group(item)
        if entries:
            groups.append(_Group(entries))
    return groups


def _derive_groups(answers: Sequence[_Answer]) -> list[_Group]:
    groups = [
        _Group((_Entry(answer.model, finding),))
        for answer in answers
        for finding in answer.findings
    ]

    def key(item: tuple[int, _Group]) -> tuple[Any, ...]:
        index, group = item
        finding = group.primary
        return (
            finding.file,
            finding.line is None,
            finding.line if finding.line is not None else 0,
            index,
        )

    return [group for _index, group in sorted(enumerate(groups), key=key)]


def _model_names(answers: Sequence[_Answer], agreement: Any) -> list[str]:
    names: list[str] = []
    for answer in answers:
        if answer.model not in names:
            names.append(answer.model)
    raw_models = _field(agreement, "models") or ()
    if not isinstance(raw_models, (str, bytes)):
        try:
            for name in raw_models:
                text = str(name)
                if text and text not in names:
                    names.append(text)
        except TypeError:
            pass
    if not names:
        names.append("")
    return names


def _finding_location(finding: Finding) -> str:
    path = _clean(finding.file) or "(no file)"
    if finding.line is not None:
        return f"{path}:{finding.line}"
    return path


def _visible_models(
    group: _Group, readable: set[str] | None
) -> list[str]:
    if readable is None:
        return list(group.models)
    return [model for model in group.models if model in readable]


def _group_block(
    group: _Group,
    total_models: int,
    readable: set[str] | None = None,
    *,
    compared: bool = True,
) -> str:
    finding = group.primary
    models = _visible_models(group, readable)
    if compared:
        attribution = (
            "- **found by "
            f"{len(models)} of {total_models}:** "
            + ", ".join(_clean(model) for model in models)
        )
    else:
        attribution = (
            "- **named by "
            + ", ".join(_clean(model) for model in models)
            + "**"
        )
    lines = [
        f"### {_finding_location(finding)}",
        "",
        f"- **What is wrong:** {_clean(finding.wrong)}",
        f"- **What happens:** {_clean(finding.effect)}",
        attribution,
    ]
    others = group.entries[1:]
    if others:
        lines.extend(
            [
                "",
                "<details>",
                "<summary>What the other models wrote</summary>",
                "",
            ]
        )
        for entry in others:
            other = entry.finding
            lines.append(
                "- **"
                + _clean(entry.model)
                + "** at "
                + _finding_location(other)
                + ": "
                + _clean(other.wrong)
                + " "
                + _clean(other.effect)
            )
        lines.extend(["", "</details>"])
    return "\n".join(lines)


def _sentence(text: str) -> str:
    value = text.strip()
    if not value:
        return ""
    if value[0].islower():
        value = value[0].upper() + value[1:]
    if not value.endswith((".", "!", "?")):
        value += "."
    return value


_FAILURE_CLAUSES: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        (
            "overloaded",
            "serviceunavailable",
            "service unavailable",
            "503",
            "429",
            "rate limit",
            "rate_limit",
            "too many requests",
            "capacity",
        ),
        "the provider is overloaded",
    ),
    (
        (
            "unauthorized",
            "authentication",
            "invalid api key",
            "invalid_api_key",
            "incorrect api key",
            "api key",
            "permission denied",
            "forbidden",
            "401",
            "403",
            "key was refused",
            "key refused",
            "refused key",
        ),
        "the key was refused",
    ),
    (
        (
            "model not found",
            "does not exist",
            "no such model",
            "unknown model",
            "not found",
            "404",
        ),
        "the model does not exist",
    ),
    (
        (
            "internalservererror",
            "internal server error",
            "badgateway",
            "bad gateway",
            "server error",
            "500",
            "502",
            "504",
        ),
        "the model server failed",
    ),
    (
        (
            "apiconnectionerror",
            "connection error",
            "connection reset",
            "connection refused",
            "connection lost",
            "connection aborted",
            "connection closed",
            "connection timed out",
            "reset by peer",
            "econnreset",
            "econnrefused",
            "network error",
            "network is unreachable",
            "broken pipe",
            "remote end closed",
            "server disconnected",
        ),
        "the connection was lost or refused",
    ),
    (
        (
            "context length",
            "context window",
            "context_length_exceeded",
            "maximum context",
            "too long",
            "too many tokens",
            "token limit",
            "reduce the length",
        ),
        "the text was too long for the model",
    ),
    (
        (
            "timed out",
            "timeout",
            "deadline",
            "time ran out",
            "time limit",
        ),
        "the time ran out",
    ),
    (
        (
            "empty answer",
            "empty response",
            "empty reply",
            "empty message",
            "empty content",
            "empty completion",
            "empty text",
            "answer is empty",
            "response is empty",
            "returned empty",
            "empty",
            "no content",
        ),
        "the answer was empty",
    ),
)

_ERROR_CLASS_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
    r"(?:Error|Exception))\b"
)
_HTTP_CODE_RE = re.compile(r"(?<!\d)([45]\d{2})(?!\d)")


_STEPS_IN_REASON = re.compile(r"gave no answer within \d+ steps")
_STEP_LIMIT_MARKERS = (
    "returned tool calls instead of an answer after",
    "run ended with empty_final:",
    "run ended with truncated:tool_calls",
)
_ASKED_FORM_MARKERS = (
    "did not answer in the asked form",
    "answer could not be read",
)


def _error_kind(reason: Any) -> str:
    text = "" if reason is None else str(reason)
    match = _ERROR_CLASS_RE.search(text)
    name = match.group(1).rsplit(".", 1)[-1] if match else ""
    code_match = _HTTP_CODE_RE.search(text)
    code = code_match.group(1) if code_match else ""
    if name and code:
        return f"the error was {name} (HTTP {code})"
    if name:
        return f"the error was {name}"
    if code:
        return f"the HTTP code was {code}"
    return ""


def _failure_clause(reason: Any) -> str:
    text = "" if reason is None else str(reason).lower()
    for markers, clause in _FAILURE_CLAUSES:
        if any(marker in text for marker in markers):
            return clause
    return _error_kind(reason) or "the model returned an error"


def failure_sentence(model: Any, reason: Any) -> str:
    """Return one short plain sentence saying why a model could not answer."""
    name = _clean(model)
    subject = f"The model {name}" if name else "A model"
    text = "" if reason is None else str(reason).lower()
    steps = _STEPS_IN_REASON.search(text)
    if steps:
        return f"{subject} {steps.group(0)}."
    if any(marker in text for marker in _STEP_LIMIT_MARKERS):
        return f"{subject} gave no answer within {REVIEW_MAX_STEPS} steps."
    if any(marker in text for marker in _ASKED_FORM_MARKERS):
        return f"{subject} did not answer in the asked form."
    return f"{subject} could not answer because {_failure_clause(reason)}."


def _summary(
    finding_count: int,
    readable: int,
    asked: int,
    failed: Sequence[_Answer],
    unreadable: Sequence[_Answer],
) -> str:
    noun = "finding" if finding_count == 1 else "findings"
    if readable == 0:
        if asked:
            lead = (
                f"No answer could be read from {asked} model"
                + ("" if asked == 1 else "s")
            )
        else:
            lead = "No answer could be read"
        if unreadable:
            lead += ": " + ", ".join(
                _clean(answer.model or "a model") for answer in unreadable
            )
    elif finding_count:
        lead = f"{finding_count} {noun} from {readable}"
        if readable != asked:
            lead += f" of {asked}"
            lead += " model" if asked == 1 else " models"
        else:
            lead += " model" if readable == 1 else " models"
    else:
        lead = (
            f"No findings from {readable} model"
            + ("" if readable == 1 else "s")
        )
    parts = [_sentence(lead)]
    for answer in failed:
        parts.append(failure_sentence(answer.model, answer.why))
    for answer in unreadable:
        parts.append(
            failure_sentence(answer.model, "did not answer in the asked form")
        )
    return " ".join(parts)


def _unreadable_note(unreadable: Sequence[_Answer]) -> str:
    if not unreadable:
        return ""
    noun = "answer" if len(unreadable) == 1 else "answers"
    names = []
    for answer in unreadable:
        name = _clean(answer.model or "a model")
        reason = _clean(answer.reason)
        if reason and reason.lower() != "answer could not be read":
            names.append(f"{name} ({reason})")
        else:
            names.append(name)
    return _sentence(
        f"{len(unreadable)} {noun} could not be read: " + ", ".join(names)
    )


def _footer(
    *,
    seconds: float,
    model_seconds: float,
    input_tokens: int,
    output_tokens: int,
    total_tokens: int,
    cost: float | None,
    cost_partial: bool,
    omitted_files: Sequence[str],
    diff_truncated: bool,
    answer_count: int,
) -> str:
    time_text = f"Time: {seconds:.1f}s"
    if answer_count > 1 and model_seconds > seconds + 0.05:
        time_text += f" (model time {model_seconds:.1f}s)"
    tokens_text = f"Tokens: {total_tokens}"
    if input_tokens or output_tokens:
        tokens_text += f" ({input_tokens} in, {output_tokens} out)"
    if cost is None:
        cost_text = "Cost: not reported"
    else:
        cost_text = f"Cost: ${cost:.4f}"
        if cost_partial:
            cost_text += " (reported by some models only)"
    if omitted_files:
        diff_text = "Diff: not shown to the models: " + ", ".join(
            _clean(path) for path in omitted_files
        )
    elif diff_truncated:
        diff_text = "Diff: part of the diff was not shown to the models"
    else:
        diff_text = "Diff: all shown to the models"
    return " · ".join([time_text, tokens_text, cost_text, diff_text])


def _missing_notice(missing: int) -> str:
    noun = "finding" if missing == 1 else "findings"
    verb = "is" if missing == 1 else "are"
    pronoun = "it was" if missing == 1 else "they were"
    return (
        f"{missing} {noun} {verb} missing because the report is too long; "
        f"{pronoun} left out from the end."
    )


def _fit(
    prefix: str,
    blocks: Sequence[str],
    footer: str,
    max_chars: int,
) -> tuple[str, int]:
    total = len(blocks)

    def assemble(shown: int) -> str:
        parts = [prefix]
        if shown:
            parts.append("\n\n".join(blocks[:shown]))
        missing = total - shown
        if missing:
            parts.append(_missing_notice(missing))
        parts.append(footer)
        return "\n\n".join(parts) + "\n"

    if max_chars <= 0:
        return "", 0
    low, high = 0, total
    best = 0
    while low <= high:
        middle = (low + high) // 2
        if len(assemble(middle)) <= max_chars:
            best = middle
            low = middle + 1
        else:
            high = middle - 1
    text = assemble(best)
    if len(text) > max_chars:
        text = text[:max_chars]
        best = 0 if total else 0
    return text, best


def _report_parts(
    answers: Any,
    agreement: Any = None,
    *,
    question: Any = None,
    omitted_files: Sequence[str] | str | None = None,
    diff_truncated: bool | None = None,
    cost_usd: Any = None,
    seconds: Any = None,
    max_chars: int = MAX_COMMENT_CHARS,
) -> tuple[dict[str, Any], str]:
    """Build the report data and its Markdown from answers and agreement groups."""
    collected = _collect_answers(answers)
    groups = _collect_groups(agreement)
    if agreement is None:
        groups = _derive_groups(collected)
    elif not groups and collected:
        groups = _derive_groups(collected)

    models = _model_names(collected, agreement)
    for group in groups:
        for model in group.models:
            if model not in models:
                models.append(model)
    if models == [""] and not collected and not groups:
        models = []
    total_models = len(models)

    failed = [answer for answer in collected if answer.failed]
    unreadable = [answer for answer in collected if answer.unreadable]
    not_readable = {
        answer.model
        for answer in collected
        if not (answer.looked and answer.readable)
    }
    readable_models = [model for model in models if model not in not_readable]
    readable_count = len(readable_models)
    readable_set = set(readable_models) if collected else None
    finding_count = len(groups)
    summary = _summary(
        finding_count, readable_count, total_models, failed, unreadable
    )

    comparison_seconds = (
        _as_float(_field(agreement, "seconds")) if agreement is not None else 0.0
    )
    comparison_input = (
        _as_int(_field(agreement, "input_tokens")) if agreement is not None else 0
    )
    comparison_output = (
        _as_int(_field(agreement, "output_tokens")) if agreement is not None else 0
    )
    comparison_tokens_value = (
        _as_int(_field(agreement, "tokens")) if agreement is not None else 0
    )
    if comparison_tokens_value == 0 and (comparison_input or comparison_output):
        comparison_tokens_value = comparison_input + comparison_output
    comparison_cost = (
        _read_cost(_field(agreement, "cost_usd")) if agreement is not None else None
    )
    comparison_called = (
        bool(_field(agreement, "called")) if agreement is not None else False
    )
    comparison_made = comparison_called or bool(
        comparison_seconds
        or comparison_input
        or comparison_output
        or comparison_tokens_value
        or comparison_cost is not None
    )

    answer_input = sum(answer.input_tokens for answer in collected)
    answer_output = sum(answer.output_tokens for answer in collected)
    answer_tokens = sum(answer.tokens for answer in collected)
    if answer_tokens == 0 and (answer_input or answer_output):
        answer_tokens = answer_input + answer_output
    input_tokens = answer_input + comparison_input
    output_tokens = answer_output + comparison_output
    total_tokens = answer_tokens + comparison_tokens_value

    answer_seconds = [answer.seconds for answer in collected if answer.seconds > 0]
    longest = max(answer_seconds, default=0.0)
    model_seconds = sum(answer_seconds) + comparison_seconds
    if seconds is not None:
        total_seconds = _as_float(seconds)
        if model_seconds <= 0:
            model_seconds = total_seconds
    else:
        total_seconds = longest + comparison_seconds

    explicit_cost = _read_cost(cost_usd)
    cost_partial = False
    if explicit_cost is not None:
        cost = explicit_cost
    else:
        reported = [
            answer.cost for answer in collected if answer.cost is not None
        ]
        expected_parts = len(collected)
        if comparison_made:
            expected_parts += 1
            if comparison_cost is not None:
                reported.append(comparison_cost)
        if not reported:
            cost = None
        else:
            cost = sum(reported)
            cost_partial = len(reported) < expected_parts

    if omitted_files is None and question is not None:
        omitted_files = _field(question, "omitted_files")
    if diff_truncated is None and question is not None:
        diff_truncated = _field(question, "truncated")
    if isinstance(omitted_files, (str, bytes)):
        omitted_list = [str(omitted_files)]
    elif omitted_files is None:
        omitted_list = []
    else:
        try:
            omitted_list = [str(path) for path in omitted_files]
        except TypeError:
            omitted_list = []
    diff_truncated = bool(diff_truncated) or bool(omitted_list)
    try:
        max_chars = int(max_chars)
    except (TypeError, ValueError):
        max_chars = MAX_COMMENT_CHARS

    header_parts = [summary]
    if readable_count > 0:
        unreadable_note = _unreadable_note(unreadable)
        if unreadable_note:
            header_parts.append(unreadable_note)
    comparison_failed = (
        agreement is not None and _field(agreement, "compared") is False
    )
    if comparison_failed:
        header_parts.append("The findings could not be compared.")
    header_parts.append(ADVICE_NOTE)
    prefix = "\n\n".join(header_parts)

    footer = _footer(
        seconds=total_seconds,
        model_seconds=model_seconds,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost=cost,
        cost_partial=cost_partial,
        omitted_files=omitted_list,
        diff_truncated=diff_truncated,
        answer_count=len(collected),
    )
    blocks = [
        _group_block(
            group,
            readable_count,
            readable_set,
            compared=not comparison_failed,
        )
        for group in groups
    ]
    markdown, shown = _fit(prefix, blocks, footer, max_chars)
    missing = max(0, finding_count - shown)

    group_data = []
    for group in groups:
        primary = group.primary
        visible = _visible_models(group, readable_set)
        group_data.append(
            {
                "file": primary.file,
                "line": primary.line,
                "wrong": primary.wrong,
                "effect": primary.effect,
                "models": visible,
                "model_count": len(visible),
                "of_models": readable_count,
                "others": [
                    {
                        "model": entry.model,
                        "file": entry.finding.file,
                        "line": entry.finding.line,
                        "wrong": entry.finding.wrong,
                        "effect": entry.finding.effect,
                    }
                    for entry in group.entries[1:]
                    if readable_set is None or entry.model in readable_set
                ],
            }
        )

    data = {
        "schema": SCHEMA,
        "summary": summary,
        "advisory": True,
        "blocks": False,
        "finding_count": finding_count,
        "shown_finding_count": shown,
        "missing_finding_count": missing,
        "models": models,
        "answered_models": readable_models,
        "failed": [
            {"model": answer.model, "reason": answer.why} for answer in failed
        ],
        "unreadable": [
            {"model": answer.model, "reason": answer.reason}
            for answer in unreadable
        ],
        "groups": group_data,
        "seconds": total_seconds,
        "model_seconds": model_seconds,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tokens": total_tokens,
        "cost_usd": cost,
        "cost_reported": cost is not None,
        "omitted_files": omitted_list,
        "diff_truncated": diff_truncated,
        "report_truncated": missing > 0,
        "comparison": (
            {
                "compared": bool(_field(agreement, "compared")),
                "reason": str(_field(agreement, "reason") or ""),
                "seconds": comparison_seconds,
                "input_tokens": comparison_input,
                "output_tokens": comparison_output,
                "tokens": comparison_tokens_value,
                "cost_usd": comparison_cost,
            }
            if agreement is not None
            else None
        ),
    }
    return data, markdown


def build_report(
    answers: Any,
    agreement: Any = None,
    *,
    question: Any = None,
    omitted_files: Sequence[str] | str | None = None,
    diff_truncated: bool | None = None,
    cost_usd: Any = None,
    seconds: Any = None,
    max_chars: int = MAX_COMMENT_CHARS,
) -> dict[str, Any]:
    """Return the data of a review report."""
    data, _markdown = _report_parts(
        answers,
        agreement,
        question=question,
        omitted_files=omitted_files,
        diff_truncated=diff_truncated,
        cost_usd=cost_usd,
        seconds=seconds,
        max_chars=max_chars,
    )
    return data


def render_report(
    answers: Any,
    agreement: Any = None,
    *,
    question: Any = None,
    omitted_files: Sequence[str] | str | None = None,
    diff_truncated: bool | None = None,
    cost_usd: Any = None,
    seconds: Any = None,
    max_chars: int = MAX_COMMENT_CHARS,
) -> str:
    """Return the Markdown of a review report."""
    _data, markdown = _report_parts(
        answers,
        agreement,
        question=question,
        omitted_files=omitted_files,
        diff_truncated=diff_truncated,
        cost_usd=cost_usd,
        seconds=seconds,
        max_chars=max_chars,
    )
    return markdown
