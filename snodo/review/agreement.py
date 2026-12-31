"""Join the findings of several models into one group per fault.

FILE: snodo/review/agreement.py

Each model reports findings in its own words, and two models often name
different lines for the same fault.  One model call decides which findings
describe the same fault.  It sees the findings numbered and answers with the
numbers only, so no text of the joining call can enter a finding or a report.
The joining call gets no file-reading tools and its tokens, time and cost are
kept with the result.

Every finding ends up in exactly one group.  An answer that leaves a finding
out, names one twice or names an unknown number loses and invents nothing:
missing findings stay in a group of their own, repeated numbers are ignored
after the first, and unknown numbers are ignored.  A group is ordered before
another when more models saw it, then by its file and line.  Two findings of
one model in one group count as one model.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from snodo.review.findings import Finding, parse_answer


@dataclass(frozen=True)
class ModelFinding:
    """One finding with the name of the model that reported it."""

    model: str
    finding: Finding

    def to_dict(self) -> dict[str, Any]:
        return {"model": self.model, "finding": self.finding.to_dict()}


@dataclass(frozen=True)
class FindingGroup:
    """One fault and the findings of the models that saw it, in their words."""

    entries: tuple[ModelFinding, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.entries, tuple):
            object.__setattr__(self, "entries", tuple(self.entries))

    @property
    def findings(self) -> tuple[Finding, ...]:
        return tuple(entry.finding for entry in self.entries)

    @property
    def models(self) -> tuple[str, ...]:
        """The models that saw this group, once each, in their input order."""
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

    @property
    def file(self) -> str:
        return self.primary.file

    @property
    def line(self) -> int | None:
        return self.primary.line

    @property
    def others(self) -> tuple[ModelFinding, ...]:
        return self.entries[1:]

    def findings_by_model(self) -> dict[str, tuple[Finding, ...]]:
        grouped: dict[str, list[Finding]] = {}
        for entry in self.entries:
            grouped.setdefault(entry.model, []).append(entry.finding)
        return {model: tuple(items) for model, items in grouped.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": [entry.to_dict() for entry in self.entries],
            "models": list(self.models),
            "model_count": self.model_count,
        }


@dataclass(frozen=True)
class ModelUsage:
    """The tokens, time and cost one comparison call used."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "seconds": self.seconds,
        }


@dataclass(frozen=True)
class Agreement:
    """The groups of findings, whether they could be compared, and its usage."""

    groups: tuple[FindingGroup, ...] = field(default_factory=tuple)
    compared: bool = True
    called: bool = False
    reason: str = ""
    models: tuple[str, ...] = ()
    finding_count: int = 0
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    model_usage: tuple[ModelUsage, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.groups, tuple):
            object.__setattr__(self, "groups", tuple(self.groups))
        if not isinstance(self.models, tuple):
            object.__setattr__(self, "models", tuple(self.models))
        if not isinstance(self.model_usage, tuple):
            object.__setattr__(self, "model_usage", tuple(self.model_usage))

    def __iter__(self):
        return iter(self.groups)

    def __len__(self) -> int:
        return len(self.groups)

    def __getitem__(self, index: int) -> FindingGroup:
        return self.groups[index]

    @property
    def tokens(self) -> int:
        return int(self.input_tokens) + int(self.output_tokens)

    @property
    def entries(self) -> tuple[ModelFinding, ...]:
        return tuple(entry for group in self.groups for entry in group.entries)

    def to_dict(self) -> dict[str, Any]:
        return {
            "compared": self.compared,
            "called": self.called,
            "reason": self.reason,
            "models": list(self.models),
            "finding_count": self.finding_count,
            "groups": [group.to_dict() for group in self.groups],
            "seconds": self.seconds,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "tokens": self.tokens,
            "cost_usd": self.cost_usd,
            "model_usage": [entry.to_dict() for entry in self.model_usage],
        }


def _coerce_finding(value: Any) -> Finding | None:
    if isinstance(value, Finding):
        return value
    if isinstance(value, Mapping):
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
    if all(hasattr(value, name) for name in ("file", "wrong", "effect")):
        return Finding(
            file=getattr(value, "file"),
            line=getattr(value, "line", None),
            wrong=getattr(value, "wrong"),
            effect=getattr(value, "effect"),
        )
    return None


def _findings_from_value(value: Any) -> list[Finding]:
    if value is None:
        return []
    single = _coerce_finding(value)
    if single is not None:
        return [single]
    if isinstance(value, Mapping) and "findings" in value:
        value = value["findings"]
    if isinstance(value, str):
        value = parse_answer(value)
    if hasattr(value, "findings") and not isinstance(value, (list, tuple)):
        value = value.findings
    if hasattr(value, "result") and not isinstance(value, (list, tuple, str, bytes, Mapping)):
        value = value.result
    if isinstance(value, str):
        value = parse_answer(value)
    if isinstance(value, Mapping):
        value = [value]
    if not isinstance(value, Iterable):
        return []
    findings: list[Finding] = []
    for item in value:
        finding = _coerce_finding(item)
        if finding is not None:
            findings.append(finding)
    return findings


def _looks_like_result(value: Any) -> bool:
    if isinstance(value, Mapping):
        names = {str(key) for key in value}
        has_model = bool(names & {"model", "name", "agent", "model_name"})
        has_findings = bool(names & {"findings", "answer", "parsed", "result"})
        return has_model and has_findings
    has_model = any(hasattr(value, name) for name in ("model", "name", "agent", "model_name"))
    has_findings = any(hasattr(value, name) for name in ("findings", "answer", "parsed", "result"))
    return has_model and has_findings


def _field(value: Any, *names: str) -> Any:
    if len(names) == 1 and isinstance(names[0], (tuple, list)):
        names = tuple(names[0])
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return None
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return None


def _result_model_and_findings(value: Any) -> tuple[str, list[Finding]]:
    model = _field(value, ("model", "name", "agent", "model_name"))
    raw = _field(value, ("findings", "answer", "parsed"))
    if raw is None:
        raw = _field(value, ("result",))
        if raw is not None and isinstance(raw, str):
            raw = parse_answer(raw)
    return ("" if model is None else str(model)), _findings_from_value(raw)


def _collect_sources(
    sources: Any,
) -> tuple[list[str], list[ModelFinding]]:
    """Read a mapping or a sequence of per-model findings in stable order."""
    models: list[str] = []
    by_model: dict[str, list[Finding]] = {}

    def add(model: str, findings: list[Finding]) -> None:
        name = str(model)
        if name not in by_model:
            models.append(name)
            by_model[name] = []
        by_model[name].extend(findings)

    if isinstance(sources, Mapping):
        for model, value in sources.items():
            add(model, _findings_from_value(value))
    elif sources is not None:
        if hasattr(sources, "answers") and not isinstance(sources, (list, tuple)):
            sources = sources.answers
        for item in sources:
            if (
                isinstance(item, (tuple, list))
                and len(item) == 2
                and not _looks_like_result(item)
                and not isinstance(item, Mapping)
            ):
                model, value = item
                add(str(model), _findings_from_value(value))
            elif _looks_like_result(item):
                model, findings = _result_model_and_findings(item)
                add(model, findings)
            elif isinstance(item, Mapping) and len(item) == 1:
                model, value = next(iter(item.items()))
                add(str(model), _findings_from_value(value))

    entries: list[ModelFinding] = []
    for model in models:
        for finding in by_model[model]:
            entries.append(ModelFinding(model=model, finding=finding))
    return models, entries


def build_agreement_prompt(entries: Sequence[ModelFinding]) -> str:
    """Build the question that asks only for the numbers that belong together."""
    lines = [
        "Below are findings about one change, reported by several models.",
        "Decide which findings describe the same fault.",
        'Answer with only this JSON, using the numbers of the findings: '
        '{"groups": [[1, 3], [2]]}',
        "Put every number in one group, write each number once, and write no "
        "other text. Do not add, remove or rewrite any finding.",
        "",
    ]
    for number, entry in enumerate(entries, start=1):
        finding = entry.finding
        location = finding.file
        if finding.line is not None:
            location = f"{location}:{finding.line}"
        lines.append(f"{number}. model: {entry.model}")
        lines.append(f"   file: {location}")
        lines.append(f"   wrong: {finding.wrong}")
        lines.append(f"   effect: {finding.effect}")
    return "\n".join(lines) + "\n"


def _json_candidates(text: str) -> Iterable[Any]:
    stripped = text.strip()
    if not stripped:
        return
    try:
        yield json.loads(stripped)
    except (ValueError, TypeError):
        pass
    for match in re.finditer(r"(```+|~~~+)[^\n]*\n(.*?)\1", text, flags=re.DOTALL):
        try:
            yield json.loads(match.group(2).strip())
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


def _number_list(value: Any) -> list[int] | None:
    if not isinstance(value, (list, tuple)):
        return None
    numbers: list[int] = []
    for item in value:
        if isinstance(item, bool):
            return None
        if isinstance(item, int):
            numbers.append(item)
        elif isinstance(item, str) and re.fullmatch(r"\s*-?\d+\s*", item):
            numbers.append(int(item))
        else:
            return None
    return numbers


def _groups_from_json(value: Any) -> list[list[int]] | None:
    if isinstance(value, Mapping):
        for key in ("groups", "clusters", "sets", "groupings", "group"):
            if key in value:
                return _groups_from_json(value[key])
        return None
    if not isinstance(value, list):
        return None
    if not value:
        return []
    if all(isinstance(item, Mapping) for item in value):
        groups: list[list[int]] = []
        for item in value:
            for key in ("findings", "numbers", "ids", "members", "group"):
                if key in item:
                    numbers = _number_list(item[key])
                    if numbers is None:
                        return None
                    groups.append(numbers)
                    break
            else:
                return None
        return groups
    if all(not isinstance(item, list) for item in value):
        numbers = _number_list(value)
        if numbers is None:
            return None
        return [[number] for number in numbers]
    groups = []
    for item in value:
        numbers = _number_list(item)
        if numbers is None:
            return None
        groups.append(numbers)
    return groups


def _groups_from_plain_text(text: str) -> list[list[int]] | None:
    groups: list[list[int]] = []
    for raw_line in text.strip().splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not re.fullmatch(r"[\[\]\(\)\{\},\s\d;-]+", line):
            return None
        numbers: list[int] = []
        for part in re.split(r"[,;\s]+", line.strip("[](){} ")):
            if not part:
                continue
            if part == "-":
                continue
            if not re.fullmatch(r"\d+", part):
                return None
            numbers.append(int(part))
        if not numbers:
            continue
        groups.append(numbers)
    return groups if groups else None


def parse_group_numbers(answer: Any) -> list[list[int]] | None:
    """Read only the numbers of a joining answer; return None when unreadable."""
    if isinstance(answer, (list, tuple)):
        return _groups_from_json(answer)
    if isinstance(answer, Mapping):
        return _groups_from_json(answer)
    text = "" if answer is None else str(answer)
    if not text.strip():
        return None
    for value in _json_candidates(text):
        groups = _groups_from_json(value)
        if groups is not None:
            return groups
    return _groups_from_plain_text(text)


def _extract_call_answer(result: Any) -> Any:
    if isinstance(result, str):
        return result
    if result is None:
        raise RuntimeError("the call returned nothing")
    error = getattr(result, "error", None)
    if error:
        raise RuntimeError(str(error))
    if isinstance(result, (list, tuple, Mapping)):
        return result
    for name in ("result", "text", "answer", "content"):
        if hasattr(result, name):
            value = getattr(result, name)
            if value is not None:
                return value
    return str(result)


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number


def _as_cost(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _usage_totals(usage: Any) -> tuple[int, int, float | None]:
    if usage is None:
        return 0, 0, None
    entries = usage if isinstance(usage, (list, tuple)) else [usage]
    total_input = 0
    total_output = 0
    total_only = 0
    total_cost: float | None = None
    for entry in entries:
        if entry is None:
            continue
        if hasattr(entry, "model_dump"):
            try:
                dumped = entry.model_dump()
            except Exception:
                dumped = None
            if isinstance(dumped, Mapping):
                entry = dumped
        input_tokens = _as_int(_field(entry, "input_tokens", "prompt_tokens"))
        output_tokens = _as_int(_field(entry, "output_tokens", "completion_tokens"))
        if input_tokens is not None:
            total_input += max(0, input_tokens)
        if output_tokens is not None:
            total_output += max(0, output_tokens)
        if input_tokens is None and output_tokens is None:
            total = _as_int(_field(entry, "total_tokens", "tokens"))
            if total is not None:
                total_only += max(0, total)
        source = _field(entry, "cost_source")
        if source in (None, "provider"):
            cost = _as_cost(_field(entry, "cost_usd", "cost"))
            if cost is not None:
                total_cost = (total_cost or 0.0) + cost
    if total_input == 0 and total_output == 0 and total_only:
        return 0, total_only, total_cost
    return total_input, total_output, total_cost


def _direct_usage(value: Any) -> tuple[int, int, float | None]:
    input_tokens = _as_int(_field(value, "input_tokens", "prompt_tokens"))
    output_tokens = _as_int(_field(value, "output_tokens", "completion_tokens"))
    total = _as_int(_field(value, "tokens", "total_tokens"))
    cost = _as_cost(_field(value, "cost_usd", "cost"))
    if input_tokens is None and output_tokens is None:
        if total is not None:
            return 0, max(0, total), cost
        return 0, 0, cost
    return max(0, input_tokens or 0), max(0, output_tokens or 0), cost


def _call_usage(result: Any) -> tuple[int, int, float | None]:
    if result is None or isinstance(result, (str, bytes, list, tuple)):
        return 0, 0, None
    if isinstance(result, Mapping):
        if "usage" in result:
            return _usage_totals(result["usage"])
        return _direct_usage(result)
    usage = getattr(result, "usage", None)
    if usage:
        return _usage_totals(usage)
    return _direct_usage(result)


def _usage_seconds(result: Any, usage: Any) -> float:
    entries = usage if isinstance(usage, (list, tuple)) else [usage]
    total_ms = 0.0
    for entry in entries:
        if entry is None:
            continue
        value = _field(entry, "duration_ms")
        if value is None and not isinstance(entry, Mapping):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number > 0:
            total_ms += number
    if total_ms > 0:
        return total_ms / 1000.0
    if not isinstance(result, (str, bytes, list, tuple, Mapping)):
        seconds = _field(result, "seconds")
        try:
            number = float(seconds)
        except (TypeError, ValueError):
            return 0.0
        if math.isfinite(number) and number > 0:
            return number
    return 0.0


def call_agent_chain(
    project_root: str,
    models: list[str],
    query: str,
    paths: list[str],
    agent_label: str,
    max_turns: int,
    max_tokens: int,
):
    """Call the recon agent path for the comparison."""
    from snodo.recon import call_agent_chain as recon_call_agent_chain

    return recon_call_agent_chain(
        project_root, models, query, paths, agent_label, max_turns, max_tokens
    )


def _normalize_models(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [value]
    else:
        try:
            raw = list(value)
        except TypeError:
            raw = [value]
    models: list[str] = []
    for item in raw:
        if item is None:
            continue
        name = str(item).strip()
        if name and name not in models:
            models.append(name)
    return models


def _default_models() -> list[str]:
    """Return every model of the recon settings, in configured order."""
    from snodo.config import ConfigManager
    from snodo.infrastructure.config import ReconConfig
    from snodo.recon import resolve_agent_model, resolve_recon_agents

    config = ConfigManager().load()
    recon_config = config.get("llm", {}).get("recon", {})
    try:
        names = ReconConfig.model_validate(recon_config).model_names()
    except Exception:
        names = []
    lanes = resolve_recon_agents(recon_models=names)
    models: list[str] = []
    for lane in lanes:
        for name in lane:
            resolved = resolve_agent_model(name)
            if resolved not in models:
                models.append(resolved)
    return models or [resolve_agent_model("default")]


def _default_model(model: str | None) -> str:
    if model:
        return model
    return _default_models()[0]


def _target_models(
    model: Any,
    models: Any,
    *,
    call: Callable[..., Any] | None,
) -> list[str]:
    explicit = _normalize_models(models)
    if not explicit:
        explicit = _normalize_models(model)
    if explicit:
        return explicit
    if call is None:
        return _default_models()
    return ["default"]


def _build_groups(
    entries: Sequence[ModelFinding],
    raw_groups: Sequence[Sequence[int]] | None,
) -> list[FindingGroup]:
    total = len(entries)
    assigned: list[int | None] = [None] * total
    grouped_indices: list[list[int]] = []

    if raw_groups is not None:
        for raw_group in raw_groups:
            indices: list[int] = []
            for number in raw_group:
                index = number - 1
                if index < 0 or index >= total:
                    continue
                if assigned[index] is not None:
                    continue
                assigned[index] = len(grouped_indices)
                indices.append(index)
            if indices:
                grouped_indices.append(sorted(indices))

    for index in range(total):
        if assigned[index] is None:
            assigned[index] = len(grouped_indices)
            grouped_indices.append([index])

    groups = [
        FindingGroup(entries=tuple(entries[index] for index in indices))
        for indices in grouped_indices
    ]

    def sort_key(item: tuple[int, FindingGroup]) -> tuple[Any, ...]:
        first_index, group = item
        finding = group.primary
        return (
            -group.model_count,
            finding.file,
            finding.line is None,
            finding.line if finding.line is not None else 0,
            first_index,
        )

    ordered = sorted(enumerate(groups), key=sort_key)
    return [group for _index, group in ordered]


def group_findings(
    sources: Any,
    call: Callable[..., Any] | None = None,
    *,
    root: str | Path = ".",
    model: Any = None,
    models: Any = None,
) -> Agreement:
    """Group the findings of several models, one group per fault.

    ``sources`` is a mapping of model name to its findings (or an answer), or
    a sequence of ``(model, findings)`` pairs or result objects.  ``call``
    replaces :func:`call_agent_chain` for the joining model call; it has the
    same seven arguments and gets no file-reading tools.  ``model`` (or
    ``models``) names the models to ask for the comparison, in order; each is
    asked in turn until one gives a readable answer.
    """
    source_models, entries = _collect_sources(sources)
    model_names = tuple(source_models)
    total = len(entries)
    if total == 0:
        return Agreement(
            groups=(),
            compared=True,
            called=False,
            models=model_names,
            finding_count=0,
        )

    models_with_findings = {entry.model for entry in entries}
    if len(model_names) <= 1 or len(models_with_findings) <= 1:
        groups = _build_groups(entries, None)
        return Agreement(
            groups=tuple(groups),
            compared=True,
            called=False,
            models=model_names,
            finding_count=total,
        )

    prompt = build_agreement_prompt(entries)
    runner = call if call is not None else call_agent_chain
    targets = _target_models(model, models, call=call)
    elapsed_total = 0.0
    input_tokens = 0
    output_tokens = 0
    cost_usd: float | None = None
    model_usage: list[ModelUsage] = []
    failures: list[str] = []
    for target_model in targets:
        started = time.monotonic()
        elapsed = 0.0
        attempt_input = 0
        attempt_output = 0
        attempt_cost: float | None = None
        try:
            raw = runner(
                str(root),
                [target_model],
                prompt,
                ["./"],
                "review-agreement",
                0,
                16000,
            )
            elapsed = max(0.0, time.monotonic() - started)
            usage = (
                raw.get("usage")
                if isinstance(raw, Mapping) and "usage" in raw
                else getattr(raw, "usage", None)
            )
            elapsed = max(elapsed, _usage_seconds(raw, usage))
            elapsed = round(elapsed, 3)
            attempt_input, attempt_output, attempt_cost = _call_usage(raw)
            answer = _extract_call_answer(raw)
            raw_groups = parse_group_numbers(answer)
            if raw_groups is None:
                raise ValueError("the answer had no readable numbers")
        except Exception as error:  # a failed attempt keeps every finding
            elapsed = round(max(elapsed, max(0.0, time.monotonic() - started)), 3)
            elapsed_total += elapsed
            input_tokens += attempt_input
            output_tokens += attempt_output
            if attempt_cost is not None:
                cost_usd = (cost_usd or 0.0) + attempt_cost
            model_usage.append(ModelUsage(
                model=target_model,
                input_tokens=attempt_input,
                output_tokens=attempt_output,
                cost_usd=attempt_cost,
                seconds=elapsed,
            ))
            failures.append(f"{target_model} ({error})")
            continue

        elapsed_total += elapsed
        input_tokens += attempt_input
        output_tokens += attempt_output
        if attempt_cost is not None:
            cost_usd = (cost_usd or 0.0) + attempt_cost
        model_usage.append(ModelUsage(
            model=target_model,
            input_tokens=attempt_input,
            output_tokens=attempt_output,
            cost_usd=attempt_cost,
            seconds=elapsed,
        ))
        groups = _build_groups(entries, raw_groups)
        return Agreement(
            groups=tuple(groups),
            compared=True,
            called=True,
            models=model_names,
            finding_count=total,
            seconds=round(elapsed_total, 3),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            model_usage=tuple(model_usage),
        )

    groups = _build_groups(entries, None)
    tried = "; ".join(failures)
    reason = (
        "the findings could not be compared: all models failed; tried "
        + tried
        if tried
        else "the findings could not be compared: no model gave a readable answer"
    )
    return Agreement(
        groups=tuple(groups),
        compared=False,
        called=True,
        reason=reason,
        models=model_names,
        finding_count=total,
        seconds=round(elapsed_total, 3),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        model_usage=tuple(model_usage),
    )
