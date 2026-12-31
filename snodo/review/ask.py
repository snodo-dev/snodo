"""Ask several models the same review question, each on its own, at once.

FILE: snodo/review/ask.py

Every chosen model gets the question and read-only tools, and none sees the
answer of another.  The calls go through the recon dispatch path that needs no
``.snodo`` folder and writes no state and no audit event.  A model that fails
or runs past the recon deadline is kept with a short reason; the answers of
the other models still count.  Secret values from the environment and
token-shaped text are taken out of every text returned.
"""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from typing import Any, Callable, Mapping, Sequence

from snodo.review.findings import Answer, Finding, parse_answer
from snodo.review.question import REVIEW_MAX_STEPS, Question

MAX_REVIEW_MODELS = 3
REVIEW_MAX_TOOL_TURNS = REVIEW_MAX_STEPS
DEFAULT_AGENT_LABEL = "review"
REDACTED = "[redacted]"
ASKED_FORM_REASON = "did not answer in the asked form"
_STEP_LIMIT_MARKERS = (
    "returned tool calls instead of an answer after",
    "run ended with empty_final:",
    "run ended with truncated:tool_calls",
)

_ENV_SECRET_NAME = re.compile(
    r"(?i)(?:key|token|secret|password|passwd|credential|auth|bearer|pat|private)"
)
_TOKEN_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:sndo_|sk-|pk-|rk-|pat-|ghp_|gho_|ghu_|ghs_|glpat-|xox[baprs]-)[A-Za-z0-9_\-]{4,}"),
    re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-.]{4,}(?:\.[A-Za-z0-9_\-.]*)?"),
)
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+"),
        r"\1 " + REDACTED,
    ),
    (
        re.compile(
            r"(?i)((?:token|api[_-]?key|api-key|password|secret|authorization)"
            r"\s*[=:]\s*)[\"']?[^\s\"',}]+"
        ),
        r"\1" + REDACTED,
    ),
    (
        re.compile(r"(?i)\b((?:sndo_|sk-|pk-|rk-|pat-|ghp_|gho_|ghu_|ghs_|glpat-|xox[baprs]-)[A-Za-z0-9_\-]{4,})\b"),
        REDACTED,
    ),
    (re.compile(r"\bAKIA[A-Z0-9]{16}\b"), REDACTED),
    (
        re.compile(r"\beyJ[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-.]{4,}(?:\.[A-Za-z0-9_\-.]*)?"),
        REDACTED,
    ),
    (
        re.compile(r"(?i)https?://[^\s/@:]+:[^\s/@]+@[^\s/]+"),
        REDACTED,
    ),
    (
        re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|\Z)"),
        REDACTED,
    ),
)


@dataclass(frozen=True)
class ModelAnswer:
    """What one model gave back, or why it gave nothing."""

    model: str
    answer: Answer
    error: str | None = None
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None

    @property
    def findings(self) -> Answer:
        return self.answer

    @property
    def text(self) -> str:
        return self.answer.text

    @property
    def unreadable_text(self) -> str:
        return "" if self.answer.readable else self.answer.text

    @property
    def reason(self) -> str:
        return self.error or self.answer.reason

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.answer.text.strip())

    @property
    def failed(self) -> bool:
        return self.error is not None

    @property
    def readable(self) -> bool:
        return self.answer.readable

    @property
    def unreadable(self) -> bool:
        return not self.answer.readable

    @property
    def tokens(self) -> int:
        return int(self.input_tokens) + int(self.output_tokens)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "findings": [finding.to_dict() for finding in self.answer],
            "readable": self.answer.readable,
            "text": self.answer.text,
            "error": self.error,
            "seconds": self.seconds,
            "tokens": self.tokens,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
        }


@dataclass(frozen=True)
class AskResult:
    """One model's answer per asked model, in the order asked."""

    answers: tuple[ModelAnswer, ...]

    def __iter__(self):
        return iter(self.answers)

    def __len__(self) -> int:
        return len(self.answers)

    def __getitem__(self, index):
        return self.answers[index]

    @property
    def model_names(self) -> tuple[str, ...]:
        return tuple(answer.model for answer in self.answers)

    @property
    def answered(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.ok)

    @property
    def failed(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.failed)

    @property
    def unreadable(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.ok and answer.unreadable)

    @property
    def has_answers(self) -> bool:
        return bool(self.answered)

    @property
    def all_failed(self) -> bool:
        return not self.has_answers

    @property
    def message(self) -> str:
        return "" if self.has_answers else "No model answered."

    @property
    def error(self) -> str | None:
        return None if self.has_answers else "No model answered."

    def by_model(self, model: str) -> ModelAnswer | None:
        for answer in self.answers:
            if answer.model == model:
                return answer
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "answers": [answer.to_dict() for answer in self.answers],
            "answered": len(self.answered),
            "all_failed": self.all_failed,
            "message": self.message,
        }


def call_agent_chain(
    project_root: str,
    models: list[str],
    query: str,
    paths: list[str],
    agent_label: str,
    max_turns: int,
    max_tokens: int,
    observer=None,
):
    """Call the recon read-only agent path, forwarding an optional observer."""
    from snodo.recon import call_agent_chain as recon_call_agent_chain

    if observer is not None:
        return recon_call_agent_chain(
            project_root, models, query, paths, agent_label, max_turns, max_tokens,
            observer=observer,
        )
    return recon_call_agent_chain(
        project_root, models, query, paths, agent_label, max_turns, max_tokens
    )


def resolve_agent_model(model: str) -> str:
    """Resolve the recon default model, or return a named model unchanged."""
    from snodo.recon import resolve_agent_model as recon_resolve_agent_model

    return recon_resolve_agent_model(model)


def _load_config() -> dict[str, Any]:
    from snodo.config import ConfigManager

    return ConfigManager().load()


def _configured_recon_models(recon: Mapping[str, Any]) -> list[str]:
    try:
        from snodo.infrastructure.config import ReconConfig

        return ReconConfig.model_validate(dict(recon)).model_names()
    except Exception:
        names: list[str] = []
        for entry in recon.get("models", []) if isinstance(recon, Mapping) else []:
            if isinstance(entry, str) and entry:
                names.append(entry)
            elif isinstance(entry, Mapping) and entry.get("model"):
                names.append(str(entry["model"]))
            elif getattr(entry, "model", None):
                names.append(str(entry.model))
        return list(dict.fromkeys(names))


def choose_models(
    models: Sequence[str] | str | None = None,
    *,
    config: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return the models to ask: caller's, else first three configured, else default."""
    explicit = _as_models(models)
    if explicit:
        return explicit

    cfg = config if config is not None else _load_config()
    llm = cfg.get("llm", {}) if isinstance(cfg, Mapping) else {}
    recon = llm.get("recon", {}) if isinstance(llm, Mapping) else {}
    if not isinstance(recon, Mapping):
        recon = {}
    configured = _configured_recon_models(recon)[:MAX_REVIEW_MODELS]
    names = configured or ["default"]
    return [resolve_agent_model(name) for name in names]


def _as_models(models: Sequence[str] | str | None) -> list[str]:
    if models is None:
        return []
    if isinstance(models, str):
        values = [models]
    else:
        try:
            values = list(models)
        except TypeError:
            values = [models]  # type: ignore[list-item]
    result: list[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _resolve_settings(config: Mapping[str, Any]) -> dict[str, Any]:
    from snodo.recon_settings import resolve_recon_settings

    return resolve_recon_settings(config)


def _environment_secrets(environ: Mapping[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    secrets: list[str] = []
    for name, value in env.items():
        if not isinstance(value, str) or len(value.strip()) < 4:
            continue
        if _ENV_SECRET_NAME.search(str(name)) or any(
            pattern.search(value) for pattern in _TOKEN_VALUE_PATTERNS
        ):
            secrets.append(value)
            stripped = value.strip()
            if stripped != value and stripped:
                secrets.append(stripped)
    return sorted(set(secrets), key=len, reverse=True)


def _redact_text(text: Any, secrets: Sequence[str] | None = None) -> str:
    value = "" if text is None else str(text)
    for secret in secrets if secrets is not None else _environment_secrets():
        if secret:
            value = value.replace(secret, REDACTED)
    for pattern, replacement in _SECRET_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def _redact_answer(answer: Answer, secrets: Sequence[str]) -> Answer:
    findings = [
        Finding(
            file=_redact_text(finding.file, secrets),
            line=finding.line,
            wrong=_redact_text(finding.wrong, secrets),
            effect=_redact_text(finding.effect, secrets),
        )
        for finding in answer
    ]
    return Answer(
        findings,
        readable=answer.readable,
        text=_redact_text(answer.text, secrets),
        reason=_redact_text(answer.reason, secrets),
    )


def _short_reason(reason: Any, secrets: Sequence[str]) -> str:
    text = " ".join(_redact_text(reason, secrets).split())
    if not text:
        return "failed"
    if len(text) > 240:
        text = text[:237] + "..."
    return text


def _read_field(value: Any, *names: str) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return None
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return None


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


def _reported_cost(entry: Any) -> float | None:
    source = _read_field(entry, "cost_source")
    if source not in (None, "provider"):
        return None
    return _as_cost(_read_field(entry, "cost_usd", "cost"))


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
        input_tokens = _as_int(_read_field(entry, "input_tokens", "prompt_tokens"))
        output_tokens = _as_int(_read_field(entry, "output_tokens", "completion_tokens"))
        if input_tokens is not None:
            total_input += max(0, input_tokens)
        if output_tokens is not None:
            total_output += max(0, output_tokens)
        if input_tokens is None and output_tokens is None:
            total = _as_int(_read_field(entry, "total_tokens", "tokens"))
            if total is not None:
                total_only += max(0, total)
        cost = _reported_cost(entry)
        if cost is not None:
            total_cost = (total_cost or 0.0) + cost
    if total_input == 0 and total_output == 0 and total_only:
        return 0, total_only, total_cost
    return total_input, total_output, total_cost


def _used_up_steps(raw_error: Any, raw: Any) -> bool:
    lowered = str(raw_error or "").lower()
    if any(marker in lowered for marker in _STEP_LIMIT_MARKERS):
        return True
    trace = _read_field(raw, "trace")
    if isinstance(trace, Mapping):
        ended = str(trace.get("ended") or "").lower()
        if ended.startswith("empty_final:") or ended == "truncated:tool_calls":
            return True
    return False


def _model_answer(
    model: str,
    raw: Any,
    started: float,
    secrets: Sequence[str],
    turns: int = REVIEW_MAX_TOOL_TURNS,
) -> ModelAnswer:
    elapsed = max(0.0, time.monotonic() - started)
    if isinstance(raw, str):
        raw_error = None
        text = raw
    elif isinstance(raw, bytes):
        raw_error = None
        text = raw.decode("utf-8", errors="replace")
    else:
        raw_error = _read_field(raw, "error")
        text = _read_field(raw, "result", "text", "answer")
        if text is None:
            text = ""
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")

    usage = _read_field(raw, "usage")
    input_tokens, output_tokens, cost_usd = _usage_totals(usage)
    if not isinstance(raw, (str, bytes)) and raw is not None:
        trace = _read_field(raw, "trace")
        if input_tokens == 0 and output_tokens == 0 and isinstance(trace, Mapping):
            input_tokens, output_tokens, trace_cost = _usage_totals(trace.get("usage"))
            if cost_usd is None:
                cost_usd = trace_cost
        if usage is None and input_tokens == 0 and output_tokens == 0:
            direct_input = _as_int(_read_field(raw, "input_tokens", "prompt_tokens"))
            direct_output = _as_int(_read_field(raw, "output_tokens", "completion_tokens"))
            direct_total = _as_int(_read_field(raw, "tokens", "total_tokens"))
            if direct_input is not None:
                input_tokens = max(0, direct_input)
            if direct_output is not None:
                output_tokens = max(0, direct_output)
            if (
                direct_input is None
                and direct_output is None
                and direct_total is not None
            ):
                output_tokens = max(0, direct_total)
            if cost_usd is None:
                cost_usd = _as_cost(_read_field(raw, "cost_usd", "cost"))

    if raw_error:
        if _used_up_steps(raw_error, raw):
            error = f"gave no answer within {turns} steps"
        else:
            error = _short_reason(raw_error, secrets)
            lowered = error.lower()
            if ("timeout" in lowered or "deadline" in lowered) and "timed out" not in lowered:
                error = "timed out: " + error
        answer = Answer([], readable=False, text=_redact_text(text or "", secrets))
        return ModelAnswer(
            model=_redact_text(model, secrets),
            answer=answer,
            error=error,
            seconds=round(elapsed, 3),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
        )

    raw_text = "" if text is None else str(text)
    if not raw_text.strip():
        return ModelAnswer(
            model=_redact_text(model, secrets),
            answer=Answer([], readable=False, text=""),
            error="empty answer",
            seconds=round(elapsed, 3),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
        )

    redacted = _redact_text(raw_text, secrets)
    parsed = _redact_answer(parse_answer(redacted), secrets)
    if not parsed.readable and parsed.reason == "answer could not be read":
        parsed = Answer(
            parsed,
            readable=False,
            text=parsed.text,
            reason=ASKED_FORM_REASON,
        )
    return ModelAnswer(
        model=_redact_text(model, secrets),
        answer=parsed,
        error=None,
        seconds=round(elapsed, 3),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


def ask_models(
    question: str | Question,
    *,
    root: str | Path = ".",
    models: Sequence[str] | str | None = None,
    call: Callable[..., Any] | None = None,
    config: Mapping[str, Any] | None = None,
    paths: str | Sequence[str] = "./",
    agent_label: str = DEFAULT_AGENT_LABEL,
    max_turns: int | None = None,
    max_tokens: int | None = None,
    deadline_seconds: float | None = None,
) -> AskResult:
    """Ask the chosen models the same question at the same time.

    ``call`` replaces :func:`call_agent_chain`; it has the same seven
    arguments and is called once per model with that model alone.  No file is
    written and no state is saved.
    """
    if isinstance(question, Question):
        question_text = question.text
    elif isinstance(question, bytes):
        question_text = question.decode("utf-8", errors="replace")
    elif question is None:
        question_text = ""
    else:
        question_text = str(question)
    if not question_text:
        raise ValueError("a review question is required")

    effective_config = config if config is not None else _load_config()
    if not isinstance(effective_config, Mapping):
        effective_config = {}
    chosen = choose_models(models, config=effective_config)
    settings = _resolve_settings(effective_config)
    turns = REVIEW_MAX_TOOL_TURNS if max_turns is None else max_turns
    tokens = int(settings["max_tokens"] if max_tokens is None else max_tokens)
    deadline = float(
        settings["deadline_seconds"] if deadline_seconds is None else deadline_seconds
    )
    if deadline <= 0:
        deadline = float(settings["deadline_seconds"])

    if isinstance(paths, (str, bytes)):
        path_list = [str(paths)]
    else:
        path_list = [str(path) for path in paths]

    secrets = _environment_secrets()
    runner = call if call is not None else call_agent_chain
    slots: list[ModelAnswer | None] = [None] * len(chosen)
    started_at: list[float] = [0.0] * len(chosen)

    def work(index: int, model: str) -> None:
        started = time.monotonic()
        started_at[index] = started
        try:
            raw = runner(
                str(root),
                [model],
                question_text,
                path_list,
                str(agent_label),
                turns,
                tokens,
            )
            slots[index] = _model_answer(model, raw, started, secrets, turns)
        except TimeoutError:
            slots[index] = ModelAnswer(
                model=_redact_text(model, secrets),
                answer=Answer([], readable=False, text=""),
                error=f"timed out after {deadline:g} seconds",
                seconds=round(max(0.0, time.monotonic() - started), 3),
            )
        except Exception as exc:  # a failed model never fails the whole review
            slots[index] = ModelAnswer(
                model=_redact_text(model, secrets),
                answer=Answer([], readable=False, text=""),
                error=_short_reason(exc, secrets),
                seconds=round(max(0.0, time.monotonic() - started), 3),
            )

    threads: list[Thread] = []
    start = time.monotonic()
    for index, model in enumerate(chosen):
        thread = Thread(target=work, args=(index, model), daemon=True)
        thread.start()
        threads.append(thread)

    deadline_at = start + deadline
    for thread in threads:
        remaining = max(0.0, deadline_at - time.monotonic())
        thread.join(remaining)

    answers: list[ModelAnswer] = []
    for index, model in enumerate(chosen):
        finished = slots[index]
        if finished is None:
            elapsed = max(0.0, time.monotonic() - (started_at[index] or start))
            finished = ModelAnswer(
                model=_redact_text(model, secrets),
                answer=Answer([], readable=False, text=""),
                error=f"timed out after {deadline:g} seconds",
                seconds=round(min(elapsed, deadline), 3),
            )
        answers.append(finished)
    return AskResult(tuple(answers))
