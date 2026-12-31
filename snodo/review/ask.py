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

import inspect
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from typing import Any, Callable, Mapping, Sequence

from snodo.review.findings import Answer, Finding, parse_answer
from snodo.review.question import Question, build_question

MAX_REVIEW_MODELS = 3
DEFAULT_AGENT_LABEL = "review"
REDACTED = "[redacted]"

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
    def answered(self) -> bool:
        return self.ok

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

    @property
    def total_tokens(self) -> int:
        return self.tokens

    @property
    def duration_seconds(self) -> float:
        return self.seconds

    @property
    def elapsed_seconds(self) -> float:
        return self.seconds

    @property
    def duration(self) -> float:
        return self.seconds

    @property
    def elapsed(self) -> float:
        return self.seconds

    @property
    def time(self) -> float:
        return self.seconds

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
    def results(self) -> tuple[ModelAnswer, ...]:
        return self.answers

    @property
    def model_answers(self) -> tuple[ModelAnswer, ...]:
        return self.answers

    @property
    def replies(self) -> tuple[ModelAnswer, ...]:
        return self.answers

    @property
    def models(self) -> tuple[ModelAnswer, ...]:
        return self.answers

    @property
    def model_names(self) -> tuple[str, ...]:
        return tuple(answer.model for answer in self.answers)

    @property
    def answered(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.ok)

    @property
    def succeeded(self) -> tuple[ModelAnswer, ...]:
        return self.answered

    @property
    def failed(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.failed)

    @property
    def failures(self) -> tuple[ModelAnswer, ...]:
        return self.failed

    @property
    def readings(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.ok)

    @property
    def unreadable(self) -> tuple[ModelAnswer, ...]:
        return tuple(answer for answer in self.answers if answer.ok and answer.unreadable)

    @property
    def has_answers(self) -> bool:
        return bool(self.answered)

    @property
    def any_answered(self) -> bool:
        return self.has_answers

    @property
    def all_failed(self) -> bool:
        return not self.has_answers

    @property
    def no_answer(self) -> bool:
        return not self.has_answers

    @property
    def ok(self) -> bool:
        return self.has_answers

    @property
    def complete(self) -> bool:
        return self.has_answers

    @property
    def message(self) -> str:
        return "" if self.has_answers else "No model answered."

    @property
    def error(self) -> str | None:
        return None if self.has_answers else "No model answered."

    @property
    def summary(self) -> str:
        return self.message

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


def call_agent_chain(*args: Any, **kwargs: Any):
    """Call the recon read-only agent path, resolving the current function."""
    from snodo.recon import call_agent_chain as recon_call_agent_chain

    return recon_call_agent_chain(*args, **kwargs)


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


# Familiar alternative names for callers and readers.
select_models = choose_models
models_for_review = choose_models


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


def _token_counts(usage: Any) -> tuple[int, int]:
    if usage is None:
        return 0, 0
    entries = usage if isinstance(usage, (list, tuple)) else [usage]
    total_input = 0
    total_output = 0
    total_only = 0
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
    if total_input == 0 and total_output == 0 and total_only:
        return 0, total_only
    return total_input, total_output


def _invoke(
    call: Callable[..., Any],
    project_root: str,
    model: str,
    query: str,
    paths: list[str],
    agent_label: str,
    max_turns: int,
    max_tokens: int,
) -> Any:
    values = {
        "project_root": project_root,
        "root": project_root,
        "repo": project_root,
        "repository": project_root,
        "models": [model],
        "model": [model],
        "query": query,
        "question": query,
        "prompt": query,
        "paths": paths,
        "path": paths,
        "agent_label": agent_label,
        "label": agent_label,
        "agent": agent_label,
        "max_turns": max_turns,
        "max_tool_turns": max_turns,
        "turns": max_turns,
        "max_tokens": max_tokens,
        "tokens": max_tokens,
    }
    positional_values = (
        project_root,
        [model],
        query,
        paths,
        agent_label,
        max_turns,
        max_tokens,
    )
    try:
        signature = inspect.signature(call)
    except (TypeError, ValueError):
        return call(*positional_values)

    parameters = list(signature.parameters.values())
    positional_capacity = sum(
        parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
        for parameter in parameters
    )
    if any(parameter.kind == parameter.VAR_POSITIONAL for parameter in parameters):
        return call(*positional_values)
    if positional_capacity >= len(positional_values):
        return call(*positional_values)

    args: list[Any] = []
    kwargs: dict[str, Any] = {}
    for parameter in parameters:
        if parameter.kind == parameter.VAR_KEYWORD:
            continue
        if parameter.name in values:
            value = values[parameter.name]
        elif parameter.default is not parameter.empty:
            continue
        elif parameter.kind == parameter.POSITIONAL_ONLY:
            value = positional_values[len(args)]
        else:
            value = None
        if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD) and not kwargs:
            args.append(value)
        else:
            kwargs[parameter.name] = value
    return call(*args, **kwargs)


def _model_answer(
    model: str,
    raw: Any,
    started: float,
    secrets: Sequence[str],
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

    input_tokens, output_tokens = _token_counts(_read_field(raw, "usage"))
    if not isinstance(raw, (str, bytes)) and raw is not None:
        trace = _read_field(raw, "trace")
        if input_tokens == 0 and output_tokens == 0 and isinstance(trace, Mapping):
            input_tokens, output_tokens = _token_counts(trace.get("usage"))

    if raw_error:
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
        )

    redacted = _redact_text(raw_text, secrets)
    parsed = _redact_answer(parse_answer(redacted), secrets)
    return ModelAnswer(
        model=_redact_text(model, secrets),
        answer=parsed,
        error=None,
        seconds=round(elapsed, 3),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _is_root_value(value: Any) -> bool:
    if isinstance(value, Path):
        return True
    if isinstance(value, Question):
        return False
    if isinstance(value, (str, os.PathLike)):
        text = os.fspath(value)
        if "\n" in text or "Review this change" in text or len(text) > 500:
            return False
        try:
            return Path(text).expanduser().is_dir()
        except OSError:
            return False
    return False


def _parse_ask_arguments(
    args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[str, str, dict[str, Any]]:
    options = dict(kwargs)
    root = options.pop(
        "project_root",
        options.pop(
            "root",
            options.pop(
                "repository_root",
                options.pop("repository", options.pop("repo", options.pop("path", None))),
            ),
        ),
    )
    question = options.pop("question", options.pop("query", options.pop("prompt", None)))
    change = options.pop("change", None)
    if question is None and change is None and args and _looks_like_change(args[0]):
        change = args[0]
        args = args[1:]
    if question is None and change is not None:
        question = build_question(change, root=root or ".")

    remaining = list(args)
    if question is None:
        for index, value in enumerate(remaining):
            if isinstance(value, Question):
                question = value
                remaining.pop(index)
                break
    if root is None:
        for index, value in enumerate(remaining):
            if _is_root_value(value):
                root = value
                remaining.pop(index)
                break
    if question is None:
        for index, value in enumerate(remaining):
            if isinstance(value, str):
                question = value
                remaining.pop(index)
                break
    if question is None:
        remaining = [value for value in remaining if value is not None]
        if remaining:
            question = str(remaining.pop(0))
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

    # Remaining positional arguments can carry models or a stand-in call.
    if options.get("models") is None:
        for index, value in enumerate(list(remaining)):
            if isinstance(value, (list, tuple, set)) or isinstance(value, str):
                options["models"] = value
                remaining.pop(index)
                break
    if options.get("call") is None and options.get("caller") is None:
        for index, value in enumerate(list(remaining)):
            if callable(value):
                options["call"] = value
                remaining.pop(index)
                break
    if options.get("config") is None:
        for index, value in enumerate(list(remaining)):
            if isinstance(value, Mapping):
                options["config"] = value
                remaining.pop(index)
                break
    return (str(root) if root is not None else "."), question_text, options


def _looks_like_change(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any(key in value for key in ("title", "description", "body", "diff", "changed_files", "files"))
    if isinstance(value, (str, bytes, Path)):
        return False
    return any(
        hasattr(value, name)
        for name in ("title", "description", "body", "diff", "changed_files", "files", "patch")
    )


def ask_models(*args: Any, **kwargs: Any) -> AskResult:
    """Ask the chosen models the same question at the same time.

    Accepts ``ask_models(question, project_root=..., models=..., call=...)``
    and the reversed positional ``ask_models(project_root, question, ...)``.
    ``call`` is a stand-in for :func:`call_agent_chain`; it is called once per
    model with that model alone.  No file is written and no state is saved.
    """
    project_root, question_text, options = _parse_ask_arguments(args, kwargs)

    call = options.pop("call", options.pop("caller", options.pop("invoke", None)))
    models_option = options.pop("models", None)
    config_option = options.pop("config", None)
    max_turns_option = options.pop("max_tool_turns", options.pop("max_turns", None))
    max_tokens_option = options.pop("max_tokens", None)
    deadline_option = options.pop(
        "deadline_seconds", options.pop("deadline", options.pop("timeout", None))
    )
    paths = options.pop("paths", ["./"])
    agent_label = options.pop("agent_label", DEFAULT_AGENT_LABEL)

    config = config_option if config_option is not None else _load_config()
    if not isinstance(config, Mapping):
        config = {}
    models = choose_models(models_option, config=config)
    settings = _resolve_settings(config)
    max_turns = int(settings["max_tool_turns"] if max_turns_option is None else max_turns_option)
    max_tokens = int(settings["max_tokens"] if max_tokens_option is None else max_tokens_option)
    deadline = float(
        settings["deadline_seconds"] if deadline_option is None else deadline_option
    )
    if deadline <= 0:
        deadline = float(settings["deadline_seconds"])

    secrets = _environment_secrets()
    runner = call if call is not None else call_agent_chain
    slots: list[ModelAnswer | None] = [None] * len(models)
    started_at: list[float] = [0.0] * len(models)

    def work(index: int, model: str) -> None:
        started = time.monotonic()
        started_at[index] = started
        try:
            raw = _invoke(
                runner,
                project_root,
                model,
                question_text,
                list(paths) if not isinstance(paths, (str, bytes)) else [str(paths)],
                str(agent_label),
                max_turns,
                max_tokens,
            )
            slots[index] = _model_answer(model, raw, started, secrets)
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
    for index, model in enumerate(models):
        thread = Thread(target=work, args=(index, model), daemon=True)
        thread.start()
        threads.append(thread)

    deadline_at = start + deadline
    for thread in threads:
        remaining = max(0.0, deadline_at - time.monotonic())
        thread.join(remaining)

    answers: list[ModelAnswer] = []
    for index, model in enumerate(models):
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


# Convenient alternative names.
ask = ask_models
ask_each_model = ask_models
ask_every_model = ask_models
ask_all = ask_models
ask_models_about_change = ask_models
ask_review = ask_models
review_models = ask_models
gather_answers = ask_models

ModelResult = ModelAnswer
ModelReply = ModelAnswer
ReviewAnswer = ModelAnswer
ReviewAnswers = AskResult
ReviewResult = AskResult
Answers = AskResult
