"""Keep the record of one review current while it runs (ADR 082 amendment).

FILE: snodo/review/run_record.py

The record itself lives in the foundation store under the snodo home.  This
module turns the progress events of a review into bounded writes: the record
is created before the first model is asked, progress is written at most once
every two seconds, and the end carries each model's answer state, tokens and
the number of findings.  A write that fails is swallowed so the review never
stops or slows because of its record.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Mapping

from snodo.infrastructure import review_runs

UPDATE_INTERVAL_SECONDS = 2.0


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _first(value: Any, *names: str) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if value.get(name) is not None:
                return value.get(name)
        return None
    for name in names:
        candidate = getattr(value, name, None)
        if candidate is not None:
            return candidate
    return None


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _event_kind(event: Any) -> str:
    if isinstance(event, Mapping):
        kind = event.get("kind")
    else:
        kind = getattr(event, "kind", None)
    return str(kind or "")


def _answer_model(answer: Any) -> str:
    value = _first(answer, "model", "name")
    if value is None:
        return ""
    return str(value).strip()


def _answer_answered(answer: Any) -> bool:
    if isinstance(answer, Mapping):
        for name in ("answered", "ok", "succeeded"):
            if name in answer:
                return bool(answer[name])
        return False
    for name in ("ok", "answered", "succeeded"):
        if hasattr(answer, name):
            return bool(getattr(answer, name))
    return False


def _answers(result: Any) -> list[Any]:
    if result is None:
        return []
    if isinstance(result, Mapping):
        answers = result.get("answers")
    else:
        answers = getattr(result, "answers", None)
    if answers is None:
        return []
    try:
        return list(answers)
    except TypeError:
        return []


class ReviewRunRecord:
    """Own one review record and write its progress without blocking the review."""

    def __init__(
        self,
        project_root: Any,
        *,
        change: Any = None,
        models: list[str] | tuple[str, ...] = (),
        interval: float | None = None,
        cloud: Any = None,
    ) -> None:
        self._project_root = project_root
        self._change = change
        self._cloud = cloud
        self._models = list(dict.fromkeys(str(model) for model in models))
        chosen_interval = UPDATE_INTERVAL_SECONDS if interval is None else interval
        self._interval = max(0.0, float(chosen_interval))
        self._lock = threading.RLock()
        self._record_id: str | None = None
        self._started = False
        self._closed = False
        self._steps: dict[str, int] = {model: 0 for model in self._models}
        self._answered: dict[str, bool] = {model: False for model in self._models}
        self._extra: list[str] = []
        self._last_write: float | None = None
        self._pending: list[review_runs.ModelRecord] | None = None
        self._dirty = False
        self._timer: threading.Timer | None = None

    def start(self) -> str | None:
        """Write the running record before the first model is asked."""
        with self._lock:
            if self._started:
                return self._record_id
            self._started = True
        try:
            record = review_runs.start_review_run(
                self._project_root,
                change=self._change,
                models=self._models,
            )
        except Exception:  # noqa: BLE001 - a record never stops a review
            record = None
        identifier = ""
        if record is not None:
            try:
                identifier = str(record.get("id") or "")
            except Exception:  # noqa: BLE001
                identifier = ""
        with self._lock:
            self._record_id = identifier or None
            self._last_write = time.monotonic()
        if self._cloud is not None and identifier:
            try:
                self._cloud.start(identifier)
            except Exception:  # noqa: BLE001, S110 - cloud reporting never stops a review
                pass
        return self._record_id

    def _ensure_model(self, model: str) -> None:
        if not model:
            return
        if model not in self._steps:
            self._steps[model] = 0
            self._answered[model] = False
            if model not in self._models:
                self._extra.append(model)

    def _model_rows(self) -> list[review_runs.ModelRecord]:
        order = list(self._models) + [name for name in self._extra if name not in self._models]
        return [
            {
                "model": model,
                "steps": int(self._steps.get(model, 0)),
                "answered": bool(self._answered.get(model, False)),
            }
            for model in order
        ]

    def observe(self, model: str, event: Any) -> None:
        """Record a step or a give-up signalled by one model's progress event."""
        kind = _event_kind(event)
        if kind == "start":
            with self._lock:
                self._ensure_model(model)
            return
        if kind not in ("tool_turn", "failure"):
            return
        with self._lock:
            self._ensure_model(model)
            if kind == "tool_turn":
                self._steps[model] = self._steps.get(model, 0) + 1
            else:
                self._answered[model] = False
            rows = self._model_rows()
        self._schedule(rows)

    def model_finished(self, model: str, ok: bool) -> None:
        """Record that a model answered or gave up."""
        with self._lock:
            self._ensure_model(model)
            self._answered[model] = bool(ok)
            rows = self._model_rows()
        self._schedule(rows)

    def _cancel_timer_locked(self) -> None:
        timer = self._timer
        self._timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:  # noqa: BLE001, S110 - a record never stops a review
                pass

    def _write_update_locked(self, rows: list[review_runs.ModelRecord]) -> None:
        if not self._record_id:
            return
        try:
            review_runs.update_review_run(self._record_id, models=rows)
        except Exception:  # noqa: BLE001, S110 - a record never stops a review
            pass

    def _schedule(self, rows: list[review_runs.ModelRecord]) -> None:
        with self._lock:
            if self._closed or not self._record_id:
                return
            self._pending = rows
            now = time.monotonic()
            last = self._last_write if self._last_write is not None else now
            elapsed = now - last
            if self._interval <= 0 or elapsed >= self._interval:
                self._cancel_timer_locked()
                self._write_update_locked(rows)
                self._last_write = now
                self._pending = None
                self._dirty = False
                return
            self._dirty = True
            if self._timer is None:
                delay = max(0.0, self._interval - elapsed)
                timer = threading.Timer(delay, self._flush_pending)
                timer.daemon = True
                self._timer = timer
                timer.start()

    def _flush_pending(self) -> None:
        with self._lock:
            self._timer = None
            if self._closed or not self._dirty or not self._record_id:
                return
            rows = self._pending or self._model_rows()
            self._write_update_locked(rows)
            self._last_write = time.monotonic()
            self._pending = None
            self._dirty = False

    def _final_rows_locked(self, result: Any) -> list[review_runs.ModelRecord]:
        order = list(self._models) + [name for name in self._extra if name not in self._models]
        answers: dict[str, Any] = {}
        for answer in _answers(result):
            name = _answer_model(answer)
            if not name:
                continue
            answers[name] = answer
            if name not in order:
                order.append(name)
                self._ensure_model(name)
        rows: list[review_runs.ModelRecord] = []
        for model in order:
            answer = answers.get(model)
            steps = int(self._steps.get(model, 0))
            if answer is not None:
                if steps == 0:
                    steps = _as_int(_first(answer, "steps", "turns", "turn_count"))
                answered = _answer_answered(answer)
                input_tokens = _as_int(_first(answer, "input_tokens", "prompt_tokens"))
                output_tokens = _as_int(_first(answer, "output_tokens", "completion_tokens"))
            else:
                answered = bool(self._answered.get(model, False))
                input_tokens = 0
                output_tokens = 0
            rows.append({
                "model": model,
                "steps": steps,
                "answered": answered,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            })
        return rows

    def finish(
        self,
        *,
        result: Any = None,
        findings: int = 0,
        failed: bool = False,
        agreement: Any = None,
    ) -> None:
        """Write the final status, finding count and per-model tokens."""
        with self._lock:
            self._closed = True
            self._cancel_timer_locked()
            rows = self._final_rows_locked(result)
            if not failed and not any(row["answered"] for row in rows):
                failed = True
            status = "failed" if failed else "complete"
            identifier = self._record_id
            count = _as_int(findings)
        if not identifier:
            return
        try:
            review_runs.finish_review_run(
                identifier,
                status=status,
                findings=count,
                models=rows,
            )
        except Exception:  # noqa: BLE001, S110 - a record never stops a review
            pass
        if self._cloud is not None:
            try:
                self._cloud.finish(
                    result=result,
                    findings=count,
                    failed=failed,
                    agreement=agreement,
                )
            except Exception:  # noqa: BLE001, S110 - cloud reporting never stops a review
                pass
