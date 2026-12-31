"""CLI review command — several models look at one change.

FILE: snodo/cli/commands/review_cmd.py

``snodo review`` puts the existing change reader, multi-model ask, agreement
and report together.  It reads only, needs no ``.snodo`` folder, and exits 0
when at least one model answered or 4 when no review was made.  It never uses
another exit code: a review advises, the protocol blocks (ADR 082).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import typer

from snodo import change_source as _change_source
from snodo.review import agreement as _agreement_module
from snodo.review import ask as _ask_module
from snodo.review import report as _report_module

EXIT_OK = 0
EXIT_NO_REVIEW = 4
SCHEMA = _report_module.SCHEMA
logger = logging.getLogger(__name__)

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
    """Track which models are still busy while the review runs."""

    def __init__(self, models: list[str]) -> None:
        self._lock = threading.Lock()
        self._busy = list(dict.fromkeys(models))

    def done(self, model: str) -> None:
        with self._lock:
            if model in self._busy:
                self._busy.remove(model)

    def busy(self) -> list[str]:
        with self._lock:
            return list(self._busy)


def _progress_enabled(stream: Any) -> bool:
    try:
        if not stream.isatty():
            return False
    except (AttributeError, OSError):
        return False
    return not (
        os.environ.get("CI")
        or "NO_COLOR" in os.environ
        or os.environ.get("TERM") == "dumb"
        or os.environ.get("SNODO_NO_SPINNER") == "1"
    )


def _ask_with_progress(
    asker: Any,
    question: Any,
    root: Path,
    models: list[str],
    config: dict[str, Any],
    tracker: _BusyTracker,
    call_seam: Any,
    call_chain: Any,
) -> Any:
    """Run ask_models in a thread and update the busy models on a terminal."""
    holder: dict[str, Any] = {}

    def target() -> None:
        try:
            def tracked(project_root, model_list, query, paths, agent_label, max_turns, max_tokens):
                model = model_list[0] if model_list else ""
                try:
                    if call_seam is not None:
                        return call_seam(
                            project_root, model_list, query, paths,
                            agent_label, max_turns, max_tokens,
                        )
                    return call_chain(
                        project_root, model_list, query, paths,
                        agent_label, max_turns, max_tokens,
                    )
                finally:
                    tracker.done(model)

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
    stream = sys.stderr
    show = _progress_enabled(stream)
    drawn = False
    next_draw = time.monotonic() + 0.2
    while worker.is_alive():
        worker.join(0.05)
        if not show or time.monotonic() < next_draw:
            continue
        busy = tracker.busy()
        label = ", ".join(busy) if busy else "waiting for answers"
        stream.write(f"\r\033[2K\033[36mReviewing…\033[0m still busy: {label}")
        stream.flush()
        drawn = True
        next_draw = time.monotonic() + 0.2
    if drawn:
        stream.write("\r\033[2K")
        stream.flush()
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
    if base is not None or head is not None:
        if not base or not head:
            raise ValueError("Provide both --base and --head, or use --pr.")
        return reader(root, base=base, head=head)
    default_branch = _default_branch(root)
    return reader(root, base=default_branch, head="HEAD")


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

    asker = _current("ask_models", _ask_module, _ORIGINAL_ASK_MODELS)
    call_chain = _current(
        "call_agent_chain", _ask_module, _ORIGINAL_CALL_AGENT_CHAIN,
    )
    tracker = _BusyTracker(available)
    try:
        result = _ask_with_progress(
            asker, question, root, available, effective_config,
            tracker, call, call_chain,
        )
    except Exception as exc:  # noqa: BLE001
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
        return _failure(message, json_output)

    joiner = _current("group_findings", _agreement_module, _ORIGINAL_GROUP_FINDINGS)
    join_model = getattr(answered[0], "model", "") or available[0]
    join_call = agreement_call
    if join_call is None:
        join_call = call if call is not None else call_chain
    try:
        agreement = joiner(result, call=join_call, root=root, model=join_model)
    except Exception as exc:  # noqa: BLE001 - a failed join keeps every finding
        reason = f"the findings could not be compared: {exc}"

        def empty_call(project_root, model_list, query, paths, agent_label, max_turns, max_tokens):
            return ""

        try:
            agreement = _ORIGINAL_GROUP_FINDINGS(
                result, call=empty_call, root=root, model=join_model,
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

    reporter = _current("build_report", _report_module, _ORIGINAL_BUILD_REPORT)
    renderer = _current(
        "render_report", _report_module, _ORIGINAL_RENDER_REPORT,
    )
    try:
        data = dict(reporter(result, agreement, question=question))
        markdown = renderer(result, agreement, question=question)
    except Exception as exc:  # noqa: BLE001
        return _failure(f"Could not build the review report: {exc}", json_output)

    data.setdefault("schema", SCHEMA)

    if output:
        try:
            Path(output).write_text(str(markdown), encoding="utf-8")
        except OSError as exc:
            return _failure(
                f"Could not write the report to {output}: {exc}. Choose a "
                "writable path with --output FILE.",
                json_output,
            )

    if json_output:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print(str(markdown), end="" if str(markdown).endswith("\n") else "\n")
    return EXIT_OK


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
