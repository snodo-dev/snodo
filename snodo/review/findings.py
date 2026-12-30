"""Read one model's answer about a change into a list of findings.

FILE: snodo/review/findings.py

A finding has a file, a line when it is known, one sentence saying what is
wrong and one saying what happens because of it.  It has no grade.  An answer
with no findings is readable and empty; an answer that cannot be read keeps
its text and is marked unreadable, so it is not mistaken for "nothing found".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence


@dataclass(frozen=True, init=False)
class Finding:
    """One fault found in the change."""

    file: str
    line: int | None
    wrong: str
    effect: str

    def __init__(
        self,
        file: str | None = None,
        line: Any = None,
        wrong: str | None = None,
        effect: str | None = None,
        **aliases: Any,
    ) -> None:
        if file is None:
            file = aliases.pop("path", None) or aliases.pop("filename", None) or aliases.pop(
                "file_path", None
            ) or aliases.pop("filepath", None)
        if wrong is None:
            wrong = (
                aliases.pop("problem", None)
                or aliases.pop("what_is_wrong", None)
                or aliases.pop("issue", None)
                or aliases.pop("message", None)
            )
        if effect is None:
            effect = (
                aliases.pop("impact", None)
                or aliases.pop("consequence", None)
                or aliases.pop("what_happens", None)
                or aliases.pop("result", None)
            )
        object.__setattr__(self, "file", "" if file is None else str(file))
        object.__setattr__(self, "line", parse_line(line))
        object.__setattr__(self, "wrong", "" if wrong is None else str(wrong))
        object.__setattr__(self, "effect", "" if effect is None else str(effect))

    @property
    def path(self) -> str:
        return self.file

    @property
    def filename(self) -> str:
        return self.file

    @property
    def line_number(self) -> int | None:
        return self.line

    @property
    def problem(self) -> str:
        return self.wrong

    @property
    def what_is_wrong(self) -> str:
        return self.wrong

    @property
    def consequence(self) -> str:
        return self.effect

    @property
    def impact(self) -> str:
        return self.effect

    @property
    def what_happens(self) -> str:
        return self.effect

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "wrong": self.wrong,
            "effect": self.effect,
        }


class Answer(list):
    """Findings read from one answer, or the unreadable text kept as given."""

    def __init__(
        self,
        findings: Iterable[Finding] = (),
        *,
        readable: bool = True,
        text: str = "",
        reason: str = "",
    ) -> None:
        super().__init__(findings)
        self.readable = bool(readable)
        self.text = text
        self.reason = reason

    @property
    def findings(self) -> "Answer":
        return self

    @property
    def unreadable(self) -> bool:
        return not self.readable

    @property
    def is_readable(self) -> bool:
        return self.readable

    @property
    def ok(self) -> bool:
        return self.readable

    @property
    def raw_text(self) -> str:
        return self.text

    @property
    def raw(self) -> str:
        return self.text

    @property
    def nothing_found(self) -> bool:
        return self.readable and not len(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "readable": self.readable,
            "findings": [finding.to_dict() for finding in self],
            "text": self.text,
        }


ParsedAnswer = Answer
ParsedFindings = Answer
FindingsAnswer = Answer

_NOTHING_RE = re.compile(
    r"^(?:nothing(?:\s+was)?\s+found|no\s+(?:findings?|issues?|problems?|defects?|faults?)"
    r"(?:\s+(?:were\s+|was\s+)?found)?|none(?:\s+found)?|nothing\s+to\s+report)"
    r"\s*[.!]?$",
    re.IGNORECASE,
)

_FILE_KEYS = ("file", "path", "filename", "file_path", "filepath", "location")
_LINE_KEYS = ("line", "line_number", "lineno", "line number", "at", "lines")
_WRONG_KEYS = (
    "wrong",
    "what_is_wrong",
    "what is wrong",
    "problem",
    "issue",
    "finding",
    "message",
    "description",
    "claim",
    "summary",
)
_EFFECT_KEYS = (
    "effect",
    "what_happens",
    "what happens",
    "consequence",
    "impact",
    "result",
    "outcome",
    "happens",
)

_FIELD_ALIASES = {
    "file": "file",
    "path": "file",
    "filename": "file",
    "file path": "file",
    "file_path": "file",
    "filepath": "file",
    "line": "line",
    "line number": "line",
    "line_number": "line",
    "lineno": "line",
    "wrong": "wrong",
    "what is wrong": "wrong",
    "what_is_wrong": "wrong",
    "problem": "wrong",
    "issue": "wrong",
    "finding": "wrong",
    "message": "wrong",
    "effect": "effect",
    "what happens": "effect",
    "what_happens": "effect",
    "consequence": "effect",
    "impact": "effect",
    "result": "effect",
    "outcome": "effect",
}

_LABEL_RE = re.compile(
    r"^\s*(?:[-*+]\s*|\d+[.)]\s*)?(?:\*\*|__)?\s*"
    r"([A-Za-z][A-Za-z _-]*?)\s*(?:\*\*|__)?\s*:\s*(?:\*\*|__)?\s*(.*)$"
)


def parse_line(value: Any) -> int | None:
    """Return a positive line number, or None when the value is no number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        if value.is_integer() and int(value) > 0:
            return int(value)
        return None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d+", text):
            number = int(text)
            return number if number > 0 else None
    return None


def _first_text(mapping: Mapping[str, Any], keys: Sequence[str]) -> str | None:
    lowered = {str(key).strip().lower(): value for key, value in mapping.items()}
    for key in keys:
        if key not in lowered:
            continue
        value = lowered[key]
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
    return None


def _first_present(mapping: Mapping[str, Any], keys: Sequence[str]) -> tuple[bool, Any]:
    lowered = {str(key).strip().lower(): value for key, value in mapping.items()}
    for key in keys:
        if key in lowered:
            return True, lowered[key]
    return False, None


def _looks_like_finding(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    lowered = {str(key).strip().lower() for key in value}
    has_file = any(key in lowered for key in _FILE_KEYS)
    has_wrong = any(key in lowered for key in _WRONG_KEYS)
    return has_file and has_wrong


def _finding_from_dict(value: Any) -> Finding | None:
    if not isinstance(value, Mapping):
        return None
    file_name = _first_text(value, _FILE_KEYS)
    wrong = _first_text(value, _WRONG_KEYS)
    effect = _first_text(value, _EFFECT_KEYS)
    if not file_name or not wrong or not effect:
        return None
    present, raw_line = _first_present(value, _LINE_KEYS)
    line = parse_line(raw_line) if present else None
    if line is None:
        match = re.match(r"^(.*):(\d+)$", file_name)
        if match and match.group(1).strip():
            file_name = match.group(1).strip()
            line = int(match.group(2)) or None
    return Finding(file=file_name, line=line, wrong=wrong, effect=effect)


def _parse_finding_dicts(values: Any) -> list[Finding] | None:
    if not isinstance(values, list):
        return None
    findings: list[Finding] = []
    for value in values:
        finding = _finding_from_dict(value)
        if finding is None:
            return None
        findings.append(finding)
    return findings


def _interpret_json(value: Any) -> list[Finding] | None:
    if isinstance(value, list):
        return _parse_finding_dicts(value)
    if isinstance(value, dict):
        if "findings" in value:
            raw = value["findings"]
            if raw is None:
                return []
            if isinstance(raw, str):
                if _is_nothing_found(raw):
                    return []
                return None
            return _parse_finding_dicts(raw)
        if _looks_like_finding(value):
            finding = _finding_from_dict(value)
            return [finding] if finding is not None else None
    return None


def _fenced_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    for match in re.finditer(r"(```+|~~~+)[^\n]*\n(.*?)\1", text, flags=re.DOTALL):
        blocks.append(match.group(2))
    if not blocks:
        for match in re.finditer(r"```+\s*(?:json)?\s*(.*?)```+", text, flags=re.DOTALL | re.IGNORECASE):
            blocks.append(match.group(1))
    return blocks


def _json_values(text: str) -> Iterable[Any]:
    stripped = text.strip()
    if stripped:
        try:
            yield json.loads(stripped)
        except (ValueError, TypeError):
            pass
    for block in _fenced_blocks(text):
        candidate = block.strip()
        if not candidate:
            continue
        try:
            yield json.loads(candidate)
        except (ValueError, TypeError):
            pass
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character not in "[{":
            continue
        try:
            value, _end = decoder.raw_decode(text, index)
        except (ValueError, json.JSONDecodeError):
            continue
        yield value


def _is_nothing_found(text: str) -> bool:
    candidate = text.strip()
    blocks = _fenced_blocks(candidate)
    if blocks and len(blocks) == 1 and candidate.startswith(("```", "~~~")):
        candidate = blocks[0].strip()
    candidate = candidate.strip("*_` ").strip()
    return bool(_NOTHING_RE.match(candidate))


def _clean_label_value(value: str) -> str:
    return value.strip().strip("*_` ").strip()


def _parse_labeled(text: str) -> list[Finding] | None:
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    last_key: str | None = None
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("```", "~~~")):
            continue
        match = _LABEL_RE.match(raw_line)
        if match:
            label = re.sub(r"[\s_-]+", " ", match.group(1).strip().lower())
            key = _FIELD_ALIASES.get(label)
            if key:
                value = _clean_label_value(match.group(2))
                if key == "file" and current.get("file"):
                    blocks.append(current)
                    current = {}
                current[key] = value
                last_key = key
                continue
        if current and last_key and raw_line[:1].isspace():
            current[last_key] = (current.get(last_key, "") + " " + stripped).strip()
    if current:
        blocks.append(current)
    if not blocks:
        return None
    findings: list[Finding] = []
    for block in blocks:
        finding = _finding_from_dict(block)
        if finding is None:
            return None
        findings.append(finding)
    return findings


def parse_answer(text: Any) -> Answer:
    """Read an answer into findings; keep unreadable answers as marked text."""
    if isinstance(text, Answer):
        return text
    raw = "" if text is None else str(text)
    if not raw.strip():
        return Answer([], readable=False, text=raw, reason="empty answer")

    if _is_nothing_found(raw):
        return Answer([], readable=True, text=raw)

    for value in _json_values(raw):
        findings = _interpret_json(value)
        if findings is not None:
            return Answer(findings, readable=True, text=raw)

    labeled = _parse_labeled(raw)
    if labeled is not None:
        return Answer(labeled, readable=True, text=raw)

    return Answer([], readable=False, text=raw, reason="answer could not be read")


# Convenient alternative names.
parse_findings = parse_answer
read_answer = parse_answer
read_findings = parse_answer
findings_from_answer = parse_answer
