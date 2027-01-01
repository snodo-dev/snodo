"""Draft decision-record rules with a model, one record at a time.

FILE: snodo/cli/commands/adr_draft.py

``snodo adr rules --draft`` asks the first configured recon model for one to
three short rules for each record in force that has no ``## Rules`` section.
The model sees the record, the titles, states and existing rules of every
other record, and the records that name this one.  A rule says what holds
today, not the history or an alternative that was rejected.

Nothing is written until a person accepts or edits the suggested rules for a
record.  An accepted record is saved immediately, so stopping part way through
loses nothing and a second start continues with the records that still lack a
Rules section.  Skip and stop write nothing for the record being reviewed.
Only the new section is appended; the rest of the record stays byte for byte,
including its line endings.

At the end the collected rules file is made exactly as ``snodo adr rules``
makes it, and the next step ``snodo adr link`` is named.  ``--accept-all`` is
the explicit form for scripts; without a terminal and without it, nothing is
written.  A failed call, or a model answer that is not a list of rule
strings, is named for that record and does not stop the others.  No MCP tool
gets this command (ADR 064), and no state, status, severity, halt type or
audit event type is added.
"""

from __future__ import annotations

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

_MAX_RULES = 3
_NUMBERED_RE = re.compile(r"^([0-9]+)")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_JSON_ARRAY = re.compile(r"\[.*\]", re.DOTALL)
_STATUS_INLINE_RE = re.compile(
    r"^\s*(?:[-*+]\s*)?\*{0,2}status\*{0,2}\s*:\s*(.*)$", re.IGNORECASE
)
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


@dataclass(frozen=True)
class _Record:
    """One readable numbered decision record in the decisions folder."""

    path: Path
    source: str
    adr: str
    title: str
    state: str
    text: str
    rules: tuple[str, ...]


def _is_terminal() -> bool:
    """Whether standard input is attached to a terminal."""
    isatty = getattr(sys.stdin, "isatty", None)
    if not callable(isatty):
        return False
    try:
        return bool(isatty())
    except Exception:
        return False


def _decision_rules():
    from snodo.cli.commands import adr_cmd

    return adr_cmd._decision_rules_module()


def _source_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _record_title(text: str) -> str:
    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            return match.group(2).strip()
    return ""


def _record_state(text: str) -> str:
    heading_body: list[str] = []
    inline: list[str] = []
    capturing = False
    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            if capturing:
                break
            if re.match(r"^status\b", match.group(2).strip(), re.IGNORECASE):
                capturing = True
            continue
        if capturing:
            if line.strip():
                heading_body.append(line.strip())
        else:
            inline_match = _STATUS_INLINE_RE.match(line)
            if inline_match and inline_match.group(1).strip():
                inline.append(inline_match.group(1).strip())
    if capturing and heading_body:
        return " ".join(heading_body)
    if inline:
        return inline[0]
    return "unstated"


def _load_records(folder: Path, root: Path) -> list[_Record]:
    records: list[_Record] = []
    for path in sorted(folder.iterdir(), key=lambda item: item.name):
        name = path.name
        if not name.lower().endswith(".md"):
            continue
        match = _NUMBERED_RE.match(name)
        if not match:
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rules = _existing_rules(text)
        records.append(
            _Record(
                path=path,
                source=_source_path(path, root),
                adr=match.group(1),
                title=_record_title(text),
                state=_record_state(text),
                text=text,
                rules=tuple(rules),
            )
        )
    return records


def _existing_rules(text: str) -> list[str]:
    decision_rules = _decision_rules()
    section = decision_rules._rules_section(text)
    if section is None:
        return []
    return list(decision_rules._rules(section))


def _names_target(text: str, target: _Record) -> bool:
    if target.path.name.lower() in text.lower():
        return True
    try:
        number = int(target.adr)
    except ValueError:
        number = None
    patterns = [
        rf"(?i)\bADR[\s_-]*#?0*{re.escape(str(number))}\b",
        rf"\b{re.escape(target.adr)}\b",
    ]
    if number is not None:
        patterns.append(rf"(?i)\brecord[\s_-]*#?0*{number}\b")
        patterns.append(rf"\[\s*(?i:ADR\s*)?0*{number}\s*\]\(")
    return any(re.search(pattern, text) for pattern in patterns)


def _prompt_for(
    target: _Record, records: Sequence[_Record], referencing: Sequence[_Record]
) -> str:
    other_lines: list[str] = []
    for record in records:
        if record.source == target.source:
            continue
        rules = "; ".join(record.rules) if record.rules else "(none yet)"
        label = record.title or record.source
        other_lines.append(f"- {label} [{record.state}]: {rules}")
    others = "\n".join(other_lines) or "(none)"
    if referencing:
        named = "\n\n".join(
            f"### {record.source}\n{record.text.strip()}" for record in referencing
        )
    else:
        named = "(none)"
    return (
        "Draft one to three short rules for the decision record below. "
        "A rule says what holds today, not the history or an alternative "
        "that was considered; write each rule as a short statement for "
        "agents.\n\n"
        "## Record to draft\n\n"
        f"{target.text.strip()}\n\n"
        "## All other records — title, state, existing rules\n\n"
        f"{others}\n\n"
        "## Records that name this one\n\n"
        f"{named}\n\n"
        "Return only a JSON list of one to three rule strings. "
        "Do not return more than three rules.\n"
    )


def _decode(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        pass
    for candidate in _JSON_ARRAY.findall(raw):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError("answer did not contain valid JSON")


def _clean_rule(raw: str) -> str:
    text = re.sub(r"\s+", " ", raw).strip()
    text = _BULLET_PREFIX_RE.sub("", text, count=1)
    return text.strip()


def _parse_rules(raw: Any) -> list[str]:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("answer was empty")
    decoded = _decode(raw)
    if not isinstance(decoded, list):
        raise ValueError("answer was not a list")
    rules: list[str] = []
    for item in decoded:
        if not isinstance(item, str):
            raise ValueError("answer was not a list of rule strings")
        cleaned = _clean_rule(item)
        if cleaned:
            rules.append(cleaned)
    if not rules:
        raise ValueError("answer contained no rules")
    return rules[:_MAX_RULES]


def _parse_edit(raw: Any) -> list[str]:
    text = str(raw).strip()
    if not text:
        return []
    if text.startswith("["):
        return _parse_rules(text)
    if "\n" in text:
        parts = [line for line in text.splitlines() if line.strip()]
    elif "|" in text:
        parts = [part for part in text.split("|") if part.strip()]
    else:
        parts = [text]
    rules: list[str] = []
    for part in parts:
        cleaned = _clean_rule(part)
        if cleaned:
            rules.append(cleaned)
    return rules[:_MAX_RULES]


def _recon_call(*args, **kwargs):
    from snodo.recon import call_agent_chain
    from snodo.recon_settings import optional_reasoning_effort_kwargs

    reasoning_effort = kwargs.pop("reasoning_effort", None)
    if reasoning_effort is not None:
        kwargs.update(optional_reasoning_effort_kwargs(
            call_agent_chain, reasoning_effort,
        ))
    return call_agent_chain(*args, **kwargs)


def _resolve_model_and_settings() -> tuple[str, dict[str, Any]]:
    from snodo.config import ConfigManager
    from snodo.infrastructure.config import ReconConfig
    from snodo.recon import resolve_agent_model, resolve_recon_agents
    from snodo.recon_settings import resolve_recon_settings

    config = ConfigManager().load()
    recon_config = config.get("llm", {}).get("recon", {})
    lanes = resolve_recon_agents(
        recon_models=ReconConfig.model_validate(recon_config).model_names()
    )
    model = resolve_agent_model(lanes[0][0] if lanes and lanes[0] else "default")
    return model, resolve_recon_settings(config)


def _call_one(
    root: Path,
    model: str,
    prompt: str,
    settings: dict[str, Any],
    caller: Callable[..., Any],
) -> list[str]:
    from snodo.recon import RECON_DEFAULT_DEADLINE_SECONDS
    from snodo.recon_settings import optional_reasoning_effort_kwargs

    call_kwargs = optional_reasoning_effort_kwargs(
        caller, settings.get("reasoning_effort"),
    )
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(
        caller,
        str(root),
        [model],
        prompt,
        ["./"],
        "adr-rules-draft",
        settings["max_tool_turns"],
        settings.get("max_tokens", 16000),
        **call_kwargs,
    )
    deadline = settings.get("deadline_seconds", RECON_DEFAULT_DEADLINE_SECONDS)
    try:
        result = future.result(timeout=deadline)
    except TimeoutError:
        future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError(f"timed out after {deadline} seconds") from None
    except Exception:
        executor.shutdown(wait=True, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)
    error = getattr(result, "error", None)
    if error:
        raise RuntimeError(str(error))
    return _parse_rules(getattr(result, "result", ""))


def _detect_newline(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    if "\r" in text and "\n" not in text:
        return "\r"
    return "\n"


def _with_rules_section(text: str, rules: Sequence[str]) -> str:
    newline = _detect_newline(text)
    if text.endswith(newline + newline):
        separator = ""
    elif text.endswith(newline) or text.endswith("\n") or text.endswith("\r"):
        separator = newline
    else:
        separator = newline + newline
    lines = ["## Rules", "", *(f"- {rule}" for rule in rules)]
    return text + separator + newline.join(lines) + newline


def _write_rules(record: _Record, rules: Sequence[str]) -> None:
    updated = _with_rules_section(record.text, rules)
    record.path.write_bytes(updated.encode("utf-8"))


_CHOICES = {
    "a": "accept",
    "accept": "accept",
    "y": "accept",
    "yes": "accept",
    "e": "edit",
    "edit": "edit",
    "s": "skip",
    "skip": "skip",
    "n": "skip",
    "no": "skip",
    "": "skip",
    "q": "stop",
    "quit": "stop",
    "stop": "stop",
}


def _choice(answer: Any) -> Optional[str]:
    return _CHOICES.get(str(answer).strip().lower())


def _say_next_step() -> None:
    print(
        "Next: run 'snodo adr link' to link the protocol to the collected rules."
    )


def _no_terminal_message() -> None:
    print(
        "Error: refusing to guess — standard input is not a terminal. "
        "Re-run with --accept-all to accept every drafted rule.",
        file=sys.stderr,
    )


def adr_draft_command(
    args: Any = None,
    ask: Optional[Callable[[str], str]] = None,
    accept_all: Optional[bool] = None,
    call: Optional[Callable[..., Any]] = None,
    project_root: Optional[Path] = None,
) -> int:
    """Draft rules with a model, ask per record, then collect the rules file."""
    if isinstance(args, bool):
        if accept_all is None:
            accept_all = args
        args = None
    if args is not None and not isinstance(args, bool):
        if accept_all is None:
            accept_all = bool(getattr(args, "accept_all", False))
    if accept_all is None:
        accept_all = False

    from snodo.cli.commands import adr_cmd
    from snodo.survey.analyzer import _detect_decision_paths

    root = Path(project_root).resolve() if project_root else adr_cmd._find_project_root()
    decision_paths = _detect_decision_paths(root)
    if not decision_paths:
        print(
            "No decision records folder was found. Start one by creating "
            "docs/decisions and adding a numbered Markdown record, for example "
            "docs/decisions/001-first-decision.md."
        )
        return 0

    folder = root / decision_paths[0]
    decision_rules = adr_cmd._decision_rules_module()
    rule_set = decision_rules.collect_rules(folder, root)
    records = _load_records(folder, root)
    missing = set(rule_set.missing)
    targets = [record for record in records if record.source in missing]

    if not targets:
        print("Every record in force already has a Rules section; nothing to draft.")
        code = adr_cmd.adr_rules_command(project_root=root)
        _say_next_step()
        return code

    if not accept_all:
        if ask is None and not _is_terminal():
            _no_terminal_message()
            return 1

    try:
        model, settings = _resolve_model_and_settings()
    except Exception as exc:
        print(f"Error: could not choose a model for drafting: {exc}", file=sys.stderr)
        return 1

    print(f"Drafting rules for {len(targets)} record(s) with model {model}.")
    caller = call or _recon_call
    ask_func = ask if ask is not None else input
    failures = 0
    succeeded = 0

    for index, target in enumerate(targets, start=1):
        referencing = [
            record
            for record in records
            if record.source != target.source and _names_target(record.text, target)
        ]
        prompt = _prompt_for(target, records, referencing)
        print()
        print(f"[{index}/{len(targets)}] {target.title or target.source}")
        try:
            suggested = _call_one(root, model, prompt, settings, caller)
        except Exception as exc:
            failures += 1
            print(
                f"Error: could not draft rules for {target.source}: {exc}",
                file=sys.stderr,
            )
            continue
        succeeded += 1
        print("Suggested rules:")
        for rule in suggested:
            print(f"  - {rule}")

        if accept_all:
            chosen = suggested
        else:
            while True:
                try:
                    answer = ask_func("Accept, edit, skip, or stop? [a/e/s/q] ")
                except (EOFError, KeyboardInterrupt):
                    print("\nStopped; nothing was written for this record.")
                    return _finish(adr_cmd, root, failures, succeeded)
                choice = _choice(answer)
                if choice is not None:
                    break
                print("Please answer a, e, s, or q.")
            if choice == "stop":
                print("Stopped; nothing was written for this record.")
                break
            if choice == "skip":
                print("Skipped; nothing was written for this record.")
                continue
            if choice == "edit":
                try:
                    edited = ask_func("New rules (separate with ' | '): ")
                except (EOFError, KeyboardInterrupt):
                    print("\nStopped; nothing was written for this record.")
                    return _finish(adr_cmd, root, failures, succeeded)
                try:
                    chosen = _parse_edit(edited)
                except ValueError as exc:
                    failures += 1
                    print(
                        f"Error: edited rules for {target.source} were not usable: "
                        f"{exc}; nothing was written for this record.",
                        file=sys.stderr,
                    )
                    continue
                if not chosen:
                    print("No rules entered; skipped; nothing was written for this record.")
                    continue
            else:
                chosen = suggested

        try:
            _write_rules(target, chosen)
        except OSError as exc:
            failures += 1
            print(f"Error: could not write {target.source}: {exc}", file=sys.stderr)
            continue
        print(f"Wrote {len(chosen)} rule(s) to {target.source}.")

    return _finish(adr_cmd, root, failures, succeeded)


def _finish(adr_cmd, root: Path, failures: int, succeeded: int) -> int:
    code = adr_cmd.adr_rules_command(project_root=root)
    _say_next_step()
    if failures and not succeeded:
        return 1
    return code
