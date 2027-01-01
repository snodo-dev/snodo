"""CLI review command — several models look at one change.

FILE: snodo/cli/commands/review_cmd.py

``snodo review`` puts the existing change reader, multi-model ask, agreement
and report together.  It reads only, needs no ``.snodo`` folder, and exits 0
when at least one model answered or 4 when no review was made.  It never uses
another exit code: a review advises, the protocol blocks (ADR 082).
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Mapping, Optional

import typer

from snodo import change_source as _change_source
from snodo.review import agreement as _agreement_module
from snodo.review import ask as _ask_module
from snodo.review import cloud_report as _cloud_report
from snodo.review import report as _report_module
from snodo.review import run_record as _run_record

EXIT_OK = 0
EXIT_FINDINGS = 2
EXIT_NO_REVIEW = 4
SCHEMA = _report_module.SCHEMA
logger = logging.getLogger(__name__)


class _ReconEmptyWarningFilter(logging.Filter):
    """Keep the recon empty-result developer line out of review output."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            message = str(record.msg)
        return "Recon agent returned empty result" not in message


@contextmanager
def _quiet_recon_empty_warning():
    recon_logger = logging.getLogger("snodo.recon")
    warning_filter = _ReconEmptyWarningFilter()
    recon_logger.addFilter(warning_filter)
    try:
        yield
    finally:
        recon_logger.removeFilter(warning_filter)

# Keep module-level names so tests and callers can replace the parts directly,
# while still honouring a replacement on the module that owns the function.
_ORIGINAL_ASK_MODELS = _ask_module.ask_models
_ORIGINAL_GROUP_FINDINGS = _agreement_module.group_findings
_ORIGINAL_BUILD_REPORT = _report_module.build_report
_ORIGINAL_RENDER_REPORT = _report_module.render_report
_ORIGINAL_READ_CHANGE = _change_source.read_change
_ORIGINAL_CALL_AGENT_CHAIN = _ask_module.call_agent_chain

ask_models = _ORIGINAL_ASK_MODELS
group_findings = _ORIGINAL_GROUP_FINDINGS
build_report = _ORIGINAL_BUILD_REPORT
render_report = _ORIGINAL_RENDER_REPORT
read_change = _ORIGINAL_READ_CHANGE
call_agent_chain = _ORIGINAL_CALL_AGENT_CHAIN


def _current(name: str, module: Any, original: Any) -> Any:
    value = globals().get(name, original)
    if value is not original:
        return value
    return getattr(module, name)


def _find_git_root(start: Path) -> Path:
    """Return the repository that contains *start*, without needing .snodo."""
    from git import Repo

    try:
        repository = Repo(str(start), search_parent_directories=True)
    except Exception as exc:  # noqa: BLE001 - GitPython raises several lookup errors
        raise ValueError(
            f"Not inside a git repository: {start}. Run `snodo review` from a "
            "repository checkout."
        ) from exc
    try:
        working_tree = repository.working_tree_dir
    finally:
        repository.close()
    if not working_tree:
        raise ValueError(
            f"Not inside a git working tree: {start}. Run `snodo review` from a "
            "repository checkout."
        )
    return Path(working_tree)


def _ref_exists(root: Path, ref: str) -> bool:
    from git import Repo

    try:
        repository = Repo(str(root))
    except Exception:  # noqa: BLE001
        return False
    try:
        repository.commit(ref)
        return True
    except Exception:  # noqa: BLE001 - any lookup failure means the ref is absent
        return False
    finally:
        repository.close()


def _default_branch(root: Path) -> str:
    """Name the repository's default branch, falling back to main or master."""
    from snodo.tools.git import resolve_base_branch

    candidates: list[str] = []
    try:
        candidate = resolve_base_branch(str(root))
    except Exception:  # noqa: BLE001 - fall through to the usual names
        candidate = ""
    if candidate:
        candidates.append(candidate)
    candidates.extend(["main", "master"])
    for candidate in candidates:
        if candidate and _ref_exists(root, candidate):
            return candidate
    try:
        from git import Repo

        repository = Repo(str(root))
        try:
            current = repository.active_branch.name
            for head in repository.heads:
                if head.name != current and _ref_exists(root, head.name):
                    candidates.append(head.name)
        finally:
            repository.close()
    except Exception:  # noqa: BLE001 - detached HEAD or another lookup failure
        logger.debug("could not list local branches for the default branch", exc_info=True)
    return candidates[0] if candidates else "main"


def _requested_models(args: Any) -> list[str]:
    values: list[str] = []
    for attribute in ("model", "models"):
        raw = getattr(args, attribute, None)
        if not raw:
            continue
        if isinstance(raw, str):
            raw = [raw]
        for item in raw:
            if item is None:
                continue
            text = str(item).strip()
            if text and text not in values:
                values.append(text)
    return values


def _provider_key_missing(config_manager: Any, model: str) -> tuple[bool, str | None, str]:
    """Return (available, provider, missing env var or empty) for *model*."""
    from snodo.config import ConfigManager

    provider = ConfigManager.provider_for_model(model)
    if provider is None:
        # An unknown namespace is left for the model call to report, so
        # stand-in and custom routing are not refused before they are asked.
        return True, None, ""
    key_available = False
    try:
        if config_manager.provider_uses_oauth(provider):
            return True, provider, ""
        key_available = bool(config_manager.get_key_for_model(model))
    except Exception:  # noqa: BLE001 - treat an unreadable key as missing
        key_available = False
    if key_available:
        return True, provider, ""
    providers = config_manager.get_providers()
    entry = providers.get(provider) if hasattr(providers, "get") else None
    env_name = str(getattr(entry, "api_key_env", "") or "") if entry is not None else ""
    return False, provider, env_name


def _missing_key_message(missing: list[tuple[str, str | None, str]]) -> str:
    parts: list[str] = []
    for model, provider, env_name in missing:
        name = provider or "the model's provider"
        if env_name:
            parts.append(
                f"No API key for {name} (model {model}): set {env_name} in the "
                f"environment, or add a key with `snodo config add {name}`."
            )
        else:
            parts.append(
                f"No API key for provider '{name}' (model {model}): add a key "
                f"with `snodo config add {name}`."
            )
    return " ".join(parts)


def _failure(message: str, json_output: bool) -> int:
    if json_output:
        print(json.dumps({"schema": SCHEMA, "ok": False, "error": message}, indent=2, sort_keys=True))
    else:
        print(f"Error: {message}", file=sys.stderr)
    return EXIT_NO_REVIEW


class _BusyTracker:
    """Hold each model's progress in memory while the review runs."""

    def __init__(self, models: list[str]) -> None:
        self._lock = threading.Lock()
        self._order = list(dict.fromkeys(models))
        self._states: dict[str, dict[str, Any]] = {
            model: {
                "state": "waiting",
                "started": None,
                "ended": None,
                "step": 0,
                "action": "",
            }
            for model in self._order
        }

    def _state(self, model: str) -> dict[str, Any]:
        state = self._states.get(model)
        if state is None:
            state = {
                "state": "waiting",
                "started": None,
                "ended": None,
                "step": 0,
                "action": "",
            }
            self._states[model] = state
            self._order.append(model)
        return state

    def start(self, model: str) -> None:
        with self._lock:
            state = self._state(model)
            if state["state"] == "waiting":
                state["state"] = "running"
                state["started"] = time.monotonic()
                state["action"] = "starting"

    def observe(self, model: str, event: Any) -> None:
        if isinstance(event, Mapping):
            kind = event.get("kind")
            detail = event.get("detail")
        else:
            kind = getattr(event, "kind", None)
            detail = getattr(event, "detail", None)
        if not isinstance(detail, Mapping):
            detail = {}
        if kind == "start":
            self.start(model)
            return
        with self._lock:
            state = self._state(model)
            if state["ended"] is not None:
                return
            if kind == "tool_turn":
                if state["started"] is None:
                    state["started"] = time.monotonic()
                state["state"] = "running"
                state["step"] += 1
                state["action"] = _describe_tools(detail)
            elif kind == "failure":
                state["state"] = "failed"
                state["action"] = "failed"
            elif kind == "finish":
                state["action"] = "finishing"
            elif kind == "failover":
                state["action"] = "switching model"

    def finish(self, model: str, *, ok: bool) -> tuple[float, bool] | None:
        with self._lock:
            state = self._state(model)
            if state["ended"] is not None:
                return None
            if state["started"] is None:
                state["started"] = time.monotonic()
            ended = time.monotonic()
            state["ended"] = ended
            state["state"] = "done" if ok else "no answer"
            return max(0.0, ended - state["started"]), bool(ok)

    def finish_pending(self) -> list[tuple[str, float, bool]]:
        finished: list[tuple[str, float, bool]] = []
        with self._lock:
            now = time.monotonic()
            for model in self._order:
                state = self._states[model]
                if state["state"] == "waiting" or state["ended"] is not None:
                    continue
                started = state["started"] or now
                state["ended"] = now
                state["state"] = "no answer"
                finished.append((model, max(0.0, now - started), False))
        return finished

    def done(self, model: str) -> None:
        self.finish(model, ok=True)

    def busy(self) -> list[str]:
        with self._lock:
            return [
                model for model in self._order
                if self._states[model]["state"] not in ("waiting", "done", "no answer")
            ]

    def lines(self, now: float) -> list[str]:
        with self._lock:
            return [
                _model_line(model, dict(self._states[model]), now)
                for model in self._order
            ]


def _sanitize(text: Any) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    if total < 60:
        return f"{total} s"
    minutes, remainder = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {remainder} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min"


def _basename(path: str) -> str:
    clean = str(path).replace("\\", "/").rstrip("/")
    return clean.rsplit("/", 1)[-1] if clean else str(path)


def _describe_tools(detail: Mapping[str, Any]) -> str:
    tools = detail.get("tools") or []
    if not isinstance(tools, (list, tuple)):
        tools = [tools]
    if not tools:
        return "working"
    last = tools[-1]
    if isinstance(last, Mapping):
        name = str(last.get("name") or "")
        arguments = last.get("arguments") or {}
    else:
        name = str(getattr(last, "name", "") or "")
        arguments = getattr(last, "arguments", {}) or {}
    path = ""
    if isinstance(arguments, Mapping):
        for key in ("path", "file", "filename", "directory", "paths", "files"):
            value = arguments.get(key)
            if isinstance(value, str) and value.strip():
                if not value.strip().startswith("<"):
                    path = value.strip()
                    break
            elif isinstance(value, (list, tuple)) and value:
                path = str(value[0])
                break
    if name in ("read_file", "read_file_lines", "read_files", "read_lines"):
        if path:
            return f"reading {_basename(path)}"
        if name == "read_files":
            return "reading files"
        return f"reading with {name}"
    if name == "list_files":
        if path and path not in (".", "./"):
            return f"listing {_basename(path)}"
        return "listing files"
    if name == "search_string":
        return "searching with search_string"
    if name == "search_symbol":
        return "searching with search_symbol"
    if name:
        return f"using {name}"
    return "working"


def _model_line(model: str, state: dict[str, Any], now: float) -> str:
    model_text = _sanitize(model)
    if state["state"] in ("done", "no answer"):
        started = state.get("started") or state.get("ended") or now
        ended = state.get("ended") or now
        label = "done" if state["state"] == "done" else "no answer"
        return f"{model_text}  {_format_duration(max(0.0, ended - started))}  {label}"
    if state["state"] in ("running", "failed"):
        started = state.get("started") or now
        elapsed = max(0.0, now - started)
        if state["state"] == "failed":
            return f"{model_text}  {_format_duration(elapsed)}  no answer"
        action = _sanitize(state.get("action") or "working")
        return (
            f"{model_text}  {_format_duration(elapsed)}  "
            f"step {int(state.get('step', 0))}  {action}"
        )
    return f"{model_text}  waiting"


def _accepts_observer(runner: Any) -> bool:
    try:
        parameters = inspect.signature(runner).parameters
    except (TypeError, ValueError):
        return False
    if "observer" in parameters:
        return True
    return any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )


def _call_with_observer(runner: Any, args: tuple[Any, ...], observer: Any) -> Any:
    if _accepts_observer(runner):
        return runner(*args, observer=observer)
    return runner(*args)


def _raw_answered(raw: Any) -> bool:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        return bool(raw.strip())
    if raw is None:
        return False
    if isinstance(raw, Mapping):
        error = raw.get("error")
        values = (raw.get("result"), raw.get("text"), raw.get("answer"))
    else:
        error = getattr(raw, "error", None)
        values = (
            getattr(raw, "result", None),
            getattr(raw, "text", None),
            getattr(raw, "answer", None),
        )
    if error:
        return False
    for value in values:
        if value is None:
            continue
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        return bool(str(value).strip())
    return False


def _progress_mode(stream: Any) -> str:
    """Return terminal, plain, or off for *stream*."""
    if os.environ.get("SNODO_NO_SPINNER") == "1":
        return "off"
    try:
        terminal = bool(stream.isatty())
    except Exception:  # noqa: BLE001 - progress never fails the review
        terminal = False
    if terminal:
        if (
            os.environ.get("CI")
            or "NO_COLOR" in os.environ
            or os.environ.get("TERM") == "dumb"
        ):
            return "off"
        return "terminal"
    return "plain"


def _progress_enabled(stream: Any) -> bool:
    return _progress_mode(stream) == "terminal"


def _deadline_seconds(config: Any) -> float:
    try:
        from snodo.recon_settings import resolve_recon_settings

        settings = resolve_recon_settings(config if isinstance(config, Mapping) else {})
        return max(0.0, float(settings["deadline_seconds"]))
    except Exception:  # noqa: BLE001 - the review call reports config errors itself
        return 300.0


def _header_line(models: list[str], deadline: float, end_time: float) -> str:
    clock = datetime.fromtimestamp(end_time).strftime("%H:%M:%S")
    count = len(models)
    noun = "model" if count == 1 else "models"
    return (
        f"Asking {count} {noun}; the wait ends at {clock} at the latest "
        f"(deadline {deadline:g} s)."
    )


def _terminal_size(stream: Any) -> tuple[int, int]:
    for width_name, height_name in (("columns", "lines"), ("width", "height")):
        try:
            columns = int(getattr(stream, width_name, 0) or 0)
            lines = int(getattr(stream, height_name, 0) or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if columns > 0 and lines > 0:
            return columns, lines
    try:
        size = os.get_terminal_size(stream.fileno())
        if size.columns > 0 and size.lines > 0:
            return int(size.columns), int(size.lines)
    except (AttributeError, OSError, ValueError):
        pass
    try:
        size = shutil.get_terminal_size((80, 24))
        return max(1, int(size.columns)), max(1, int(size.lines))
    except Exception:  # noqa: BLE001 - progress never fails the review
        return 80, 24


def _compose_lines(header: str, rows: list[str], height: int) -> list[str]:
    max_lines = max(1, int(height))
    if max_lines == 1:
        return [header]
    all_lines = [header] + list(rows)
    if len(all_lines) <= max_lines:
        return all_lines
    if max_lines == 2:
        return [header, rows[0]] if rows else [header]
    shown_count = max_lines - 2
    if len(rows) <= shown_count:
        return ([header] + list(rows))[:max_lines]
    hidden = len(rows) - shown_count
    noun = "model" if hidden == 1 else "models"
    return [header] + list(rows[:shown_count]) + [f"… and {hidden} more {noun}"]


class _TerminalProgress:
    """Renew a bounded block of lines in place on *stream*."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._previous = 0
        self._drawn = False

    def draw(
        self,
        lines: list[str],
        *,
        width: int,
        height: int,
        final: bool = False,
    ) -> None:
        limit = max(1, int(height))
        width = max(1, int(width))
        fitted: list[str] = []
        for line in list(lines)[:limit] or [""]:
            clean = _sanitize(line)
            if len(clean) > width:
                clean = clean[:width] if width == 1 else clean[: width - 1] + "…"
            fitted.append(clean)
        output: list[str] = []
        if self._drawn:
            if self._previous > 1:
                output.append(f"\033[{self._previous - 1}A")
            output.append("\r")
        for index, line in enumerate(fitted):
            if index:
                output.append("\n")
            output.append("\r\033[2K" + line)
        if self._drawn and self._previous > len(fitted):
            for _ in range(len(fitted), self._previous):
                output.append("\n\r\033[2K")
            output.append(f"\033[{self._previous - len(fitted)}A")
            output.append("\r")
        if final:
            output.append("\r\n")
        try:
            self._stream.write("".join(output))
            self._stream.flush()
        except Exception:  # noqa: BLE001 - progress never fails the review
            return
        self._drawn = True
        self._previous = 0 if final else len(fitted)


def _write_plain(stream: Any, lock: threading.Lock, line: str) -> None:
    try:
        with lock:
            stream.write(_sanitize(line) + "\n")
            stream.flush()
    except Exception:  # noqa: BLE001 - progress never fails the review
        return


def _ask_with_progress(
    asker: Any,
    question: Any,
    root: Path,
    models: list[str],
    config: dict[str, Any],
    tracker: _BusyTracker,
    call_seam: Any,
    call_chain: Any,
    record: Any = None,
) -> Any:
    """Run ask_models in a thread and show each model's progress on stderr."""
    stream = sys.stderr
    mode = _progress_mode(stream)
    deadline = _deadline_seconds(config)
    header = _header_line(models, deadline, time.time() + deadline)
    write_lock = threading.Lock()
    terminal = _TerminalProgress(stream) if mode == "terminal" else None

    def draw_terminal(now: float, *, final: bool = False) -> None:
        width, height = _terminal_size(stream)
        rows = tracker.lines(now)
        terminal.draw(
            _compose_lines(header, rows, height),
            width=width,
            height=height,
            final=final,
        )

    def plain_finished(model: str, finished: tuple[float, bool] | None) -> None:
        if finished is None:
            return
        seconds, ok = finished
        label = "done" if ok else "no answer"
        _write_plain(
            stream, write_lock,
            f"{model}  {_format_duration(seconds)}  {label}",
        )

    if mode == "plain":
        _write_plain(stream, write_lock, header)
    elif terminal is not None:
        draw_terminal(time.monotonic())

    holder: dict[str, Any] = {}

    def target() -> None:
        try:
            def tracked(project_root, model_list, query, paths, agent_label, max_turns, max_tokens):
                model = model_list[0] if model_list else ""
                tracker.start(model)
                if mode == "plain":
                    _write_plain(stream, write_lock, f"{model}  started")
                def observer(event, name=model):
                    tracker.observe(name, event)
                    if record is not None:
                        record.observe(name, event)
                args = (
                    project_root, model_list, query, paths,
                    agent_label, max_turns, max_tokens,
                )
                try:
                    if call_seam is not None:
                        raw = _call_with_observer(call_seam, args, observer)
                    else:
                        raw = _call_with_observer(call_chain, args, observer)
                except BaseException:
                    finished = tracker.finish(model, ok=False)
                    if record is not None:
                        record.model_finished(model, False)
                    if mode == "plain":
                        plain_finished(model, finished)
                    raise
                ok = _raw_answered(raw)
                finished = tracker.finish(model, ok=ok)
                if record is not None:
                    record.model_finished(model, ok)
                if mode == "plain":
                    plain_finished(model, finished)
                return raw

            holder["result"] = asker(
                question,
                root=root,
                models=models,
                config=config,
                call=tracked,
            )
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller thread
            holder["error"] = exc

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    next_draw = time.monotonic() + 0.05
    while worker.is_alive():
        worker.join(0.02)
        if terminal is not None and time.monotonic() >= next_draw:
            draw_terminal(time.monotonic())
            next_draw = time.monotonic() + 0.05
    pending = tracker.finish_pending()
    if record is not None:
        for model, _seconds, ok in pending:
            record.model_finished(model, ok)
    if mode == "plain":
        for model, seconds, ok in pending:
            plain_finished(model, (seconds, ok))
    if terminal is not None:
        draw_terminal(time.monotonic(), final=True)
    if "error" in holder:
        raise holder["error"]
    return holder["result"]

def _read_the_change(
    root: Path,
    base: str | None,
    head: str | None,
    pr: Any,
    provider: Any,
) -> Any:
    reader = _current("read_change", _change_source, _ORIGINAL_READ_CHANGE)
    if pr is not None:
        if base is not None or head is not None:
            raise ValueError("Use --pr, or --base and --head, not both.")
        return reader(root, change_request=pr, provider=provider)
    if base is None:
        base = _default_branch(root)
    if head is None:
        head = "HEAD"
    return reader(root, base=base, head=head)


def review_command(
    args: Any,
    *,
    provider: Any = None,
    call: Any = None,
    agreement_call: Any = None,
    config: dict[str, Any] | None = None,
) -> int:
    """Review a change with several models and return 0 or 4."""
    from snodo.config import ConfigManager

    base = getattr(args, "base", None)
    head = getattr(args, "head", None)
    pr = getattr(args, "pr", None)
    if pr is None:
        pr = getattr(args, "change_request", None)
    output = getattr(args, "output", None)
    json_output = bool(
        getattr(args, "json", None)
        if getattr(args, "json", None) is not None
        else getattr(args, "json_output", False)
    )

    try:
        root = _find_git_root(Path.cwd())
    except ValueError as exc:
        return _failure(str(exc), json_output)

    try:
        change = _read_the_change(root, base, head, pr, provider)
    except Exception as exc:  # noqa: BLE001 - ChangeError or provider failure
        message = str(exc) or "The change could not be read."
        if "no changes found" in message.lower():
            if base is None and head is None and pr is None:
                default_branch = _default_branch(root)
                message = (
                    f"The current branch adds nothing to the default branch "
                    f"{default_branch}. Name another branch with --base and "
                    "--head, or a pull request with --pr."
                )
            else:
                message = (
                    message.rstrip(".") + ". Name another branch with --base "
                    "and --head, or a pull request with --pr."
                )
        return _failure(message, json_output)

    try:
        effective_config = config if config is not None else ConfigManager().load()
    except Exception as exc:  # noqa: BLE001
        return _failure(
            f"Could not read the snodo configuration: {exc}. Fix the config "
            "file or put the provider key in the environment.",
            json_output,
        )

    explicit = _requested_models(args)
    try:
        models = _ask_module.choose_models(explicit or None, config=effective_config)
        resolved_models = [_ask_module.resolve_agent_model(model) for model in models]
    except Exception as exc:  # noqa: BLE001
        return _failure(
            f"Could not choose the review models: {exc}. Name one with --model "
            "provider/model or configure llm.recon.models.",
            json_output,
        )

    config_manager = ConfigManager()
    available: list[str] = []
    missing: list[tuple[str, str | None, str]] = []
    for model in resolved_models:
        ok, provider_name, env_name = _provider_key_missing(config_manager, model)
        if ok:
            available.append(model)
        else:
            missing.append((model, provider_name, env_name))
    if not available:
        message = _missing_key_message(missing) or (
            "No model is available to review this change. Name one with --model "
            "provider/model and set its key."
        )
        return _failure(message, json_output)
    if missing and not json_output:
        for model, provider_name, env_name in missing:
            hint = f" ({env_name} is not set)" if env_name else ""
            print(
                f"Warning: skipping {model}: no API key for {provider_name or 'provider'}{hint}.",
                file=sys.stderr,
            )

    try:
        from snodo.review.question import build_question

        question = build_question(change, root=root)
    except Exception as exc:  # noqa: BLE001
        return _failure(f"Could not build the review question: {exc}", json_output)

    cloud = _cloud_report.CloudReviewReport(
        root, change=change, models=available, config=effective_config,
    )
    record = _run_record.ReviewRunRecord(
        root, change=change, models=available, cloud=cloud,
    )
    result: Any = None
    agreement: Any = None
    finding_count = 0
    try:
        record.start()
        asker = _current("ask_models", _ask_module, _ORIGINAL_ASK_MODELS)
        call_chain = _current(
            "call_agent_chain", _ask_module, _ORIGINAL_CALL_AGENT_CHAIN,
        )
        tracker = _BusyTracker(available)
        try:
            with _quiet_recon_empty_warning():
                result = _ask_with_progress(
                    asker, question, root, available, effective_config,
                    tracker, call, call_chain, record=record,
                )
        except Exception as exc:  # noqa: BLE001
            record.finish(result=None, findings=0, failed=True)
            return _failure(
                f"The review could not be run: {exc}. Check the model names and "
                "keys with `snodo models --check`.",
                json_output,
            )

        answered = list(getattr(result, "answered", ()) or ())
        if not answered and hasattr(result, "answers"):
            answered = [
                answer for answer in result.answers
                if getattr(answer, "ok", False)
            ]
        if not answered:
            failed = list(getattr(result, "failed", ()) or ())
            if not failed and hasattr(result, "answers"):
                failed = [
                    answer for answer in result.answers
                    if getattr(answer, "failed", False) or not getattr(answer, "ok", False)
                ]
            details = " ".join(
                _report_module.failure_sentence(
                    getattr(answer, "model", ""),
                    getattr(answer, "reason", None)
                    or getattr(answer, "error", None)
                    or "no answer",
                )
                for answer in failed
            )
            message = "No model answered."
            if details:
                message += f" {details}"
            message += (
                " Check the model names and keys with `snodo models --check`, then "
                "try again with --model provider/model."
            )
            record.finish(result=result, findings=0, failed=True)
            return _failure(message, json_output)

        joiner = _current("group_findings", _agreement_module, _ORIGINAL_GROUP_FINDINGS)
        # Ask the models that answered, fastest first, until one can compare.
        def _speed(item: tuple[int, Any]) -> tuple[float, int]:
            index, answer = item
            try:
                seconds = float(getattr(answer, "seconds", 0.0) or 0.0)
            except (TypeError, ValueError):
                seconds = 0.0
            return (seconds, index)

        join_models: list[str] = []
        for _index, answer in sorted(enumerate(answered), key=_speed):
            name = str(getattr(answer, "model", "") or "").strip()
            if name and name not in join_models:
                join_models.append(name)
        if not join_models:
            join_models = [available[0]]
        join_call = agreement_call
        if join_call is None:
            join_call = call if call is not None else call_chain
        with _quiet_recon_empty_warning():
            try:
                agreement = joiner(
                    result, call=join_call, root=root, model=join_models,
                )
            except Exception as exc:  # noqa: BLE001 - a failed join keeps every finding
                reason = f"the findings could not be compared: {exc}"

                def empty_call(project_root, model_list, query, paths, agent_label, max_turns, max_tokens):
                    return ""

                try:
                    agreement = _ORIGINAL_GROUP_FINDINGS(
                        result, call=empty_call, root=root, model=join_models,
                    )
                    if getattr(agreement, "reason", ""):
                        agreement = _agreement_module.Agreement(
                            groups=agreement.groups,
                            compared=False,
                            called=True,
                            reason=reason,
                            models=agreement.models,
                            finding_count=agreement.finding_count,
                            seconds=getattr(agreement, "seconds", 0.0),
                            input_tokens=getattr(agreement, "input_tokens", 0),
                            output_tokens=getattr(agreement, "output_tokens", 0),
                            cost_usd=getattr(agreement, "cost_usd", None),
                            model_usage=getattr(agreement, "model_usage", ()),
                        )
                except Exception:  # noqa: BLE001
                    agreement = _agreement_module.Agreement(
                        groups=(),
                        compared=False,
                        called=True,
                        reason=reason,
                        models=tuple(
                            getattr(answer, "model", "")
                            for answer in getattr(result, "answers", ())
                        ),
                        finding_count=0,
                    )
        finding_count = len(getattr(agreement, "groups", ()) or ())

        reporter = _current("build_report", _report_module, _ORIGINAL_BUILD_REPORT)
        renderer = _current(
            "render_report", _report_module, _ORIGINAL_RENDER_REPORT,
        )
        try:
            data = dict(reporter(result, agreement, question=question))
            markdown = renderer(result, agreement, question=question)
        except Exception as exc:  # noqa: BLE001
            record.finish(result=result, findings=finding_count, agreement=agreement)
            return _failure(f"Could not build the review report: {exc}", json_output)

        data.setdefault("schema", SCHEMA)

        if output:
            try:
                Path(output).write_text(str(markdown), encoding="utf-8")
            except OSError as exc:
                record.finish(result=result, findings=finding_count, agreement=agreement)
                return _failure(
                    f"Could not write the report to {output}: {exc}. Choose a "
                    "writable path with --output FILE.",
                    json_output,
                )

        record.finish(
            result=result,
            findings=data.get("finding_count", finding_count),
            agreement=agreement,
        )
        if json_output:
            print(json.dumps(data, indent=2, sort_keys=True))
        else:
            print(str(markdown), end="" if str(markdown).endswith("\n") else "\n")
        # Let scripts tell a clean change from one with findings.
        return EXIT_FINDINGS if data.get("finding_count", finding_count) else EXIT_OK
    except KeyboardInterrupt:
        record.finish(
            result=result, findings=finding_count, failed=True, agreement=agreement,
        )
        raise


def register(app: typer.Typer) -> None:
    """Register the top-level review command onto app."""

    @app.command()
    def review(
        base: Optional[str] = typer.Option(
            None, "--base",
            help="Base git ref to compare from (default: repository default branch)",
        ),
        head: Optional[str] = typer.Option(
            None, "--head",
            help="Head git ref to compare to (default: current HEAD)",
        ),
        pr: Optional[int] = typer.Option(
            None, "--pr",
            help="Pull or merge request number, resolved by the code-host provider",
        ),
        model: Optional[List[str]] = typer.Option(
            None, "--model",
            help="Model to ask; repeat for several models (default: configured recon models, up to three)",
        ),
        output: Optional[Path] = typer.Option(
            None, "--output",
            help="Write the Markdown report to FILE",
        ),
        json_output: bool = typer.Option(
            False, "--json",
            help="Print the review data with schema snodo.review.v1",
        ),
    ):
        """Ask several models what they think about a change."""
        args = SimpleNamespace(
            base=base, head=head, pr=pr, model=model,
            output=output, json=json_output,
        )
        raise typer.Exit(code=review_command(args))
