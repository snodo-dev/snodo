"""Guided getting-started flow for ``snodo start``.

The command only asks and shows. What is done lives in ``snodo/start``:
``steps`` says where the person is, ``models_step`` handles model access and
the model check, ``project_step`` chooses a project and writes house rules,
and ``first_run`` starts and reads the first task.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import sys
import textwrap
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import typer

from snodo.cli.json_output import emit_json, schema_name
from snodo.start import first_run, memory, models_step, project_step, starters
from snodo.start import steps as steps_module

INTRO = "snodo runs on this computer. You do not need snodo cloud to use it."
CARRY_ON = "When the above is fixed, `snodo start` carries on from there."
DEFAULT_WIDTH = 80
POLL_SECONDS = 0.5
MODEL_PAGE_SIZE = 10
MODEL_BOTH_NOTE = "One model for both works; a second model for the checks finds more."
TURN_LIMIT_LINE = "Coder turn limit set to 30."

_MARK_RE = re.compile(r"(?m)^(\s*)([✓!›])")


def register(app: typer.Typer) -> None:
    """Register the top-level ``start`` command on *app*."""
    _claim_help_panel()

    @app.command()
    def start(
        again: bool = typer.Option(False, "--again", help="Forget the chosen project and the first task, and keep everything else"),
        json_output: bool = typer.Option(False, "--json", help="Print the steps as JSON and ask nothing"),
    ):
        """Walk through the six getting-started steps, one question at a time."""
        code = start_command(again=again, json_output=json_output)
        if code:
            raise typer.Exit(code=code)


def start_command(args: Any = None, *, again: bool | None = None, json_output: bool | None = None, json: bool | None = None) -> int:
    """Run the getting-started flow and return its exit code."""
    if args is not None and not isinstance(args, bool):
        if again is None:
            again = bool(getattr(args, "again", False))
        if json_output is None:
            json_output = bool(getattr(args, "json", getattr(args, "json_output", False)))
    elif isinstance(args, bool) and again is None:
        again = args
    if json is not None and json_output is None:
        json_output = bool(json)
    again = bool(again)
    json_output = bool(json_output)

    if again:
        _forget_project_and_task()

    if json_output:
        steps = steps_module.read_steps()
        emit_json(_steps_payload(steps))
        return 0

    screen = _Screen()
    steps = steps_module.read_steps()
    if not _is_interactive():
        return _render_overview(screen, steps)
    try:
        return _run_interactive(screen, steps)
    except KeyboardInterrupt:
        screen.print()
        screen.print("Cancelled.")
        return 130


# ---------------------------------------------------------------------------
# Small screen helpers
# ---------------------------------------------------------------------------


def _claim_help_panel() -> None:
    """Keep ``start`` in the top-level Daily loop help panel.

    The panel inventory lives in :mod:`snodo.cli.main`; the discovery loop
    reads it after calling each command module's ``register``.
    """
    main_module = sys.modules.get("snodo.cli.main")
    if main_module is None:
        return
    panels = getattr(main_module, "HELP_PANELS", None)
    if isinstance(panels, dict) and isinstance(panels.get("Daily loop"), set):
        panels["Daily loop"].add("start")


def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError):
        return False


def _is_interactive() -> bool:
    return _is_tty(sys.stdin) and _is_tty(sys.stdout)


def _color_enabled() -> bool:
    if os.environ.get("NO_COLOR") is not None:
        return False
    return _is_tty(sys.stdout)


def _terminal_width() -> int:
    try:
        columns = shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns
    except Exception:
        columns = DEFAULT_WIDTH
    try:
        return max(20, int(columns))
    except (TypeError, ValueError):
        return DEFAULT_WIDTH


def _wrap_line(line: str, width: int) -> list[str]:
    if not line or len(line) <= width:
        return [line]
    indent = line[: len(line) - len(line.lstrip(" "))]
    body = line[len(indent) :]
    if not body.strip():
        return [line]
    subsequent = indent + "  "
    if len(subsequent) >= width - 4:
        subsequent = indent
    wrapper = textwrap.TextWrapper(width=max(width, len(subsequent) + 4), initial_indent=indent, subsequent_indent=subsequent, break_long_words=True, break_on_hyphens=False)
    return wrapper.wrap(body) or [line]


def _color_line(line: str) -> str:
    colors = {"✓": "\033[32m", "!": "\033[33m", "›": "\033[36m"}
    return _MARK_RE.sub(lambda match: f"{match.group(1)}{colors[match.group(2)]}{match.group(2)}\033[0m", line)


class _Screen:
    """Print short, wrapped lines with home-view marks and colours."""

    def __init__(self) -> None:
        self.width = _terminal_width()
        self.color = _color_enabled()

    def print(self, text: str = "") -> None:
        if text == "":
            print()
            return
        for physical in str(text).split("\n"):
            for wrapped in _wrap_line(physical, self.width):
                print(_color_line(wrapped) if self.color else wrapped)

    def prompt(self, prompt: str) -> str:
        return _ask(prompt)


def _ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        return ""


def _read_secret(prompt: str) -> str:
    """Read a key without showing it; an empty line goes back."""
    try:
        return getpass.getpass(prompt)
    except (EOFError, OSError):
        return _ask(prompt)


# ---------------------------------------------------------------------------
# Step status rendering
# ---------------------------------------------------------------------------


def _step_fields(step: Any) -> tuple[str, str, bool, str, tuple[str, ...], tuple[str, ...]]:
    return (str(getattr(step, "id", "")), str(getattr(step, "title", "")), bool(getattr(step, "done", False)), str(getattr(step, "fact", "") or ""), tuple(getattr(step, "missing", ()) or ()), tuple(getattr(step, "commands", ()) or ()))


def _done_line(step: Any) -> str:
    _id, title, _done, fact, _missing, _commands = _step_fields(step)
    return f"✓ {title}   {fact}" if fact.strip() else f"✓ {title}"


def _render_missing(screen: _Screen, step: Any) -> None:
    _id, _title, _done, _fact, missing, commands = _step_fields(step)
    shown = False
    for sentence in dict.fromkeys(item for item in missing if item):
        screen.print(f"  {sentence}")
        shown = True
    for command in dict.fromkeys(item for item in commands if item):
        screen.print(f"    {command}")
        shown = True
    if not shown:
        screen.print("  Not done yet.")


def _steps_payload(steps: list[Any]) -> dict[str, Any]:
    rows = []
    next_id = None
    for step in steps:
        step_id, title, done, fact, missing, commands = _step_fields(step)
        rows.append({"id": step_id, "title": title, "done": done, "fact": fact, "missing": list(missing), "commands": list(commands)})
        if not done and next_id is None:
            next_id = step_id
    return {"schema": schema_name("start"), "ok": True, "complete": next_id is None, "steps": rows, "next_step": next_id}


def _render_overview(screen: _Screen, steps: list[Any]) -> int:
    screen.print(INTRO)
    screen.print()
    complete = True
    for index, step in enumerate(steps, start=1):
        _id, title, done, _fact, _missing, _commands = _step_fields(step)
        if done:
            screen.print(_done_line(step))
        else:
            complete = False
            screen.print(f"! {title}  step {index} of 6")
            _render_missing(screen, step)
    if not complete:
        screen.print()
        screen.print(CARRY_ON)
        return 1
    return 0


def _forget_project_and_task() -> None:
    current = memory.load_start()
    memory.save_start(replace(current, project=None, starter=None, job=None))


def _find_step(steps: list[Any], step_id: str) -> Any | None:
    for step in steps:
        if getattr(step, "id", "") == step_id:
            return step
    return None


# ---------------------------------------------------------------------------
# Interactive flow
# ---------------------------------------------------------------------------


def _parent_or_same(path: Path, root: Path) -> bool:
    try:
        resolved_path = path.resolve()
        resolved_root = root.resolve()
    except (OSError, RuntimeError):
        resolved_path, resolved_root = path, root
    return resolved_path == resolved_root or resolved_root in resolved_path.parents


def _ask_repository_choice(screen: _Screen) -> bool:
    current = memory.load_start()
    remembered_raw = getattr(current, "project", None)
    if not remembered_raw:
        return False
    repo = _current_git_repo()
    if repo is None:
        return False
    remembered = Path(str(remembered_raw)).expanduser()
    try:
        repo_resolved = repo.resolve()
        remembered_resolved = remembered.resolve()
    except (OSError, RuntimeError):
        repo_resolved, remembered_resolved = repo, remembered
    try:
        cwd = Path.cwd()
    except OSError:
        cwd = remembered
    if repo_resolved == remembered_resolved or _parent_or_same(cwd, remembered_resolved):
        return False
    screen.print("  You are in a git repository that is not the remembered project.")
    screen.print(_choice_line(1, repo_resolved.name or "this repository", f"this git repository ({_display_path(repo_resolved)})"))
    screen.print(_choice_line(2, remembered_resolved.name or "remembered project", f"the project you chose ({_display_path(remembered_resolved)})"))
    while True:
        answer = _ask("Choose [1]: ").strip()
        if not answer:
            index = 1
            break
        if answer.isdigit() and 1 <= int(answer) <= 2:
            index = int(answer)
            break
        screen.print("Choose 1-2.")
    if index == 2:
        return False
    memory.save_start(replace(current, project=str(repo_resolved), starter=None, job=None))
    return True


def _run_interactive(screen: _Screen, steps: list[Any]) -> int:
    screen.print(INTRO)
    screen.print()
    if _ask_repository_choice(screen):
        steps = steps_module.read_steps()
    current_steps = list(steps)
    completed_now: set[str] = set()
    context: dict[str, Any] = {}

    for index, (step_id, _title) in enumerate(steps_module.STEP_TITLES, start=1):
        step = _find_step(current_steps, step_id)
        if step is None:
            continue

        if step_id == "what_happened":
            _id, title, done, _fact, _missing, _commands = _step_fields(step)
            if not done:
                screen.print(f"› {title}  step {index} of 6")
                _render_missing(screen, step)
                screen.print()
                screen.print(CARRY_ON)
                return 1
            show_detail = bool(completed_now or getattr(memory.load_start(), "job", None))
            if show_detail:
                screen.print(f"› {title}  step {index} of 6")
                _handle_what_happened(screen, context)
            else:
                screen.print(_done_line(step))
            if context.get("interrupted"):
                return 130
            continue

        if bool(getattr(step, "done", False)):
            if step_id not in completed_now:
                screen.print(_done_line(step))
            continue

        _id, title, _done, _fact, _missing, _commands = _step_fields(step)
        screen.print(f"› {title}  step {index} of 6")
        handler = _HANDLERS.get(step_id)
        if handler is not None:
            handler(screen, step, context)
        if context.get("interrupted"):
            return 130

        current_steps = steps_module.read_steps()
        refreshed = _find_step(current_steps, step_id)
        if refreshed is not None and bool(getattr(refreshed, "done", False)):
            completed_now.add(step_id)
            continue
        _render_missing(screen, refreshed if refreshed is not None else step)
        screen.print()
        screen.print(CARRY_ON)
        return 1

    return 0


# ---------------------------------------------------------------------------
# Step 1: Model access
# ---------------------------------------------------------------------------


def _handle_model_access(screen: _Screen, step: Any, context: dict[str, Any]) -> None:
    while True:
        screen.print("  1. Use my own API key")
        screen.print("  2. Sign in to snodo cloud, to get a prefilled setup and a free allowance")
        answer = _ask("Choose [1]: ").strip()
        if answer in ("", "1"):
            outcome = _own_key_flow(screen)
            if outcome == "back":
                screen.print()
                continue
            return
        if answer == "2":
            outcome = _sign_in_flow(screen)
            if outcome == "back":
                screen.print()
                continue
            return
        screen.print("Choose 1 or 2.")


def _choose_provider(screen: _Screen) -> str:
    try:
        names = list(models_step.provider_choices())
    except Exception:
        names = []
    if not names:
        names = list(getattr(models_step, "OFFERED_PROVIDERS", ()))
    if not names:
        return ""
    screen.print("  Providers:")
    for number, name in enumerate(names, start=1):
        screen.print(f"    {number}. {name}")
    while True:
        answer = _ask("Provider [1]: ").strip()
        if not answer:
            return names[0]
        if answer in names:
            return answer
        if answer.isdigit():
            index = int(answer)
            if 1 <= index <= len(names):
                return names[index - 1]
        screen.print(f"Choose 1-{len(names)}.")


def _hide_key(text: Any, key: str) -> str:
    value = str(text or "")
    return value.replace(key, "[redacted]") if key else value


def _choice_name(choice: Any) -> str:
    return str(getattr(choice, "model", "") or getattr(choice, "id", "") or "")


def _choice_sort_key(choice: Any) -> tuple[bool, str]:
    return (not bool(getattr(choice, "tools", False)), _choice_name(choice).lower())


def _choice_marks(choice: Any) -> str:
    marks = [] if getattr(choice, "tools", False) else ["no tools"]
    if getattr(choice, "free", False):
        marks.append("free")
    return f"  ({', '.join(marks)})" if marks else ""


def _show_model_choices(screen: _Screen, choices: list[Any]) -> None:
    for number, choice in enumerate(choices[:MODEL_PAGE_SIZE], start=1):
        screen.print(f"    {number}. {_choice_name(choice)}{_choice_marks(choice)}")
    remaining = len(choices) - MODEL_PAGE_SIZE
    if remaining > 0:
        screen.print(f"    ... and {remaining} more; type part of a name to narrow the list.")


def _exact_model_choice(choices: list[Any], answer: str) -> Any | None:
    wanted = answer.strip().lower()
    if not wanted:
        return None
    for field in ("model", "id", "name"):
        for choice in choices:
            if str(getattr(choice, field, "") or "").lower() == wanted:
                return choice
    return None


def _matching_model_choices(choices: list[Any], query: str) -> list[Any]:
    wanted = query.strip().lower()
    if not wanted:
        return []
    return [choice for choice in choices if any(wanted in str(getattr(choice, field, "") or "").lower() for field in ("model", "id", "name"))]


def _choose_model(screen: _Screen, choices: tuple[Any, ...], *, question: str, default: str | None = None, typed_ok: bool = False) -> str:
    ordered = sorted(choices, key=_choice_sort_key)
    visible = list(ordered)
    while True:
        if visible:
            _show_model_choices(screen, visible)
        elif typed_ok:
            screen.print("  Type a model name for this provider.")
        if default:
            answer = _ask(f"{question} [{default}]: ").strip()
            if not answer:
                return default
        else:
            answer = _ask(f"{question}: ").strip()
            if not answer:
                screen.print("Type a number or a model name.")
                continue
        if ordered and answer.isdigit():
            index = int(answer)
            shown = visible[:MODEL_PAGE_SIZE]
            if 1 <= index <= len(shown):
                return _choice_name(shown[index - 1])
            screen.print(f"Choose 1-{len(shown)}.")
            continue
        if not ordered:
            if typed_ok:
                return answer
            screen.print("No model list is available; type a model name.")
            continue
        exact = _exact_model_choice(ordered, answer)
        if exact is not None:
            return _choice_name(exact)
        matched = _matching_model_choices(ordered, answer)
        if matched:
            visible = matched
            continue
        screen.print(f"No model contains {answer}. Type a number, a full name, or part of a name.")


def _choose_role_models(screen: _Screen, choices: tuple[Any, ...]) -> tuple[str, str] | None:
    screen.print(f"  {MODEL_BOTH_NOTE}")
    coder = _choose_model(screen, choices, question="Model that writes the code", typed_ok=True)
    if not coder:
        return None
    validator = _choose_model(screen, choices, question="Model that checks the work", default=coder, typed_ok=True)
    return coder, validator


def _own_key_flow(screen: _Screen) -> str | bool:
    provider = _choose_provider(screen)
    if not provider:
        screen.print("No provider is available to choose from.")
        return False
    key = _read_secret(f"API key for {provider}: ")
    if not key.strip():
        return "back"
    key = key.strip()
    try:
        result = models_step.use_own_key(provider, key)
    except Exception as error:
        screen.print(f"The key could not be stored: {_hide_key(error, key)}")
        return False
    if not getattr(result, "ok", False):
        message = getattr(result, "message", "") or "The key could not be stored."
        screen.print(_hide_key(message, key))
        return False

    turn_set = bool(getattr(result, "max_tool_turns_set", False))
    announced_turn = TURN_LIMIT_LINE in str(getattr(result, "message", "") or "")
    choices = tuple(getattr(result, "models", ()) or ())
    if not choices:
        message = str(getattr(result, "message", "") or "")
        if message:
            screen.print(_hide_key(message, key))
    chosen = _choose_role_models(screen, choices)
    if chosen is None:
        return False
    coder, validator = chosen
    try:
        applied = models_step.use_own_key(provider, key, coder_model=coder, validator_model=validator)
    except Exception as error:
        screen.print(f"The chosen models could not be saved: {_hide_key(error, key)}")
        return False
    if not getattr(applied, "ok", True):
        message = getattr(applied, "message", "")
        if message:
            screen.print(_hide_key(message, key))
        return False
    turn_set = turn_set or bool(getattr(applied, "max_tool_turns_set", False))
    applied_message = str(getattr(applied, "message", "") or "")
    if turn_set and not (announced_turn or TURN_LIMIT_LINE in applied_message):
        screen.print(TURN_LIMIT_LINE)
    return True


def _sign_in_flow(screen: _Screen) -> str | bool:
    def show_line(line: str) -> None:
        text = str(line or "").rstrip("\r\n")
        if text.strip():
            screen.print(text)

    try:
        result = models_step.sign_in(on_line=show_line)
    except Exception as error:
        screen.print(f"Sign-in did not complete: {error}")
        return False
    message = getattr(result, "message", "")
    if message:
        screen.print(message)
    if not getattr(result, "ok", False):
        if getattr(result, "cancelled", False):
            return "back"
        return False

    try:
        preview = models_step.pull_starter_config()
    except Exception as error:
        screen.print(f"The cloud config 'starter' could not be fetched: {error}")
        return True
    if getattr(preview, "no_starter", False):
        screen.print(getattr(preview, "message", ""))
        return True
    if not getattr(preview, "ok", False):
        if getattr(preview, "message", ""):
            screen.print(preview.message)
        return True
    if getattr(preview, "unchanged", False):
        if getattr(preview, "message", ""):
            screen.print(preview.message)
        try:
            turn_set = bool(models_step.ensure_coder_turn_limit())
        except Exception:
            turn_set = False
        if turn_set:
            screen.print(TURN_LIMIT_LINE)
        return True
    if getattr(preview, "needs_agreement", False):
        _render_config_changes(screen, preview)
        answer = _ask("Use the cloud config 'starter'? [y/N]: ").strip().lower()
        if answer not in ("y", "yes"):
            screen.print("Your config was left as it is.")
            return True
        try:
            applied = models_step.pull_starter_config(agreed=True)
        except Exception as error:
            screen.print(f"The cloud config 'starter' could not be applied: {error}")
            return True
        applied_message = str(getattr(applied, "message", "") or "")
        if applied_message:
            screen.print(applied_message)
        if getattr(applied, "max_tool_turns_set", False) and TURN_LIMIT_LINE not in applied_message:
            screen.print(TURN_LIMIT_LINE)
        return True
    if getattr(preview, "message", ""):
        screen.print(preview.message)
    return True


def _render_config_changes(screen: _Screen, preview: Any) -> None:
    changes = tuple(getattr(preview, "changes", ()) or ())
    dropped = tuple(getattr(preview, "dropped", ()) or ())
    if changes:
        screen.print("  The cloud config 'starter' would change:")
        for change in changes:
            text = getattr(change, "text", "") or getattr(change, "path", "")
            if text:
                screen.print(f"    {text}")
    if dropped:
        screen.print("  It would drop:")
        for change in dropped:
            text = getattr(change, "text", "") or getattr(change, "path", "")
            if text:
                screen.print(f"    {text}")
    missing = tuple(getattr(preview, "missing", ()) or ())
    if missing:
        screen.print("  It still needs keys: " + ", ".join(str(item) for item in missing))


# ---------------------------------------------------------------------------
# Step 2: Models
# ---------------------------------------------------------------------------


def _role_label(role: str) -> str:
    return {
        "coder": "writes the code",
        "validator": "checks the work",
        "classifier": "sorts the work",
        "recon": "looks around the code",
    }.get(role, role or "model")


def _handle_models(screen: _Screen, step: Any, context: dict[str, Any]) -> None:
    try:
        result = models_step.check_models()
    except Exception as error:
        screen.print(f"The model check could not run: {error}")
        return
    roles = tuple(getattr(result, "roles", ()) or ())
    for role in roles:
        role_name = str(getattr(role, "role", "") or "")
        label = _role_label(role_name)
        model = str(getattr(role, "model", "") or "")
        answered = getattr(role, "answered", None)
        sentence = str(getattr(role, "sentence", "") or "")
        if answered is True:
            screen.print(f"✓ {label}   {model}   answered")
        else:
            detail = sentence or "did not answer"
            if role_name and detail.startswith(f"{role_name} "):
                detail = label + detail[len(role_name) :]
            screen.print(f"! {label}   {model}")
            screen.print(f"    {detail}")
    if not roles and getattr(result, "ok", True):
        screen.print("  No configured models needed checking.")


# ---------------------------------------------------------------------------
# Step 3: Project
# ---------------------------------------------------------------------------


def _display_path(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).expanduser() if str(value).startswith("~") else str(value)
    try:
        path = Path(text).expanduser().resolve()
        home = Path.home().resolve()
        if path == home:
            return "~"
        return "~/" + path.relative_to(home).as_posix()
    except Exception:
        return str(value)


def _current_git_repo() -> Path | None:
    try:
        from git import InvalidGitRepositoryError, NoSuchPathError, Repo

        try:
            repo = Repo(str(Path.cwd()), search_parent_directories=True)
        except (InvalidGitRepositoryError, NoSuchPathError):
            return None
        working = getattr(repo, "working_tree_dir", None)
        if not working:
            return None
        return Path(working).resolve()
    except Exception:
        return None


def _choice_line(number: int, label: str, description: str) -> str:
    pad = max(1, 20 - len(label))
    return f"  {number}. {label}{' ' * pad}{description}"


def _handle_project(screen: _Screen, step: Any, context: dict[str, Any]) -> None:
    current = memory.load_start()
    if getattr(current, "project", None):
        return  # Chosen already; the missing checks are shown, not asked again.

    options: list[tuple[str, Any]] = []
    repo = _current_git_repo()
    if repo is not None:
        options.append(("repo", repo))
    try:
        starter_rows = list(starters.list_starters())
    except Exception as error:
        screen.print(f"The starter projects could not be listed: {error}")
        return
    for starter in starter_rows:
        options.append(("starter", starter))
    options.append(("own", None))

    for number, (kind, value) in enumerate(options, start=1):
        if kind == "repo":
            label = value.name or "this repository"
            description = f"this git repository ({_display_path(value)})"
            screen.print(_choice_line(number, label, description))
        elif kind == "starter":
            summary = str(getattr(value, "summary", "") or getattr(value, "description", ""))
            screen.print(_choice_line(number, str(value.id), summary))
        else:
            screen.print(_choice_line(number, "A project of mine", "any git repository on this computer"))

    while True:
        answer = _ask("Choose [1]: ").strip()
        if not answer:
            index = 1
            break
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            index = int(answer)
            break
        screen.print(f"Choose 1-{len(options)}.")

    kind, value = options[index - 1]
    try:
        if kind == "repo":
            project_step.choose_own_project(str(value))
        elif kind == "starter":
            default_folder = str(Path.home() / str(value.id))
            prompt = f"Folder [{_display_path(default_folder)}]: "
            folder = _ask(prompt).strip() or default_folder
            choice = project_step.choose_starter(str(value.id), folder)
            created_path = getattr(choice, "path", folder)
            screen.print(f"✓ created {_display_path(created_path)}, with a first commit")
        else:
            default_folder = str(Path.cwd())
            prompt = f"Folder [{_display_path(default_folder)}]: "
            folder = _ask(prompt).strip() or default_folder
            project_step.choose_own_project(folder)
    except Exception as error:
        screen.print(str(error))


# ---------------------------------------------------------------------------
# Step 4: House rules
# ---------------------------------------------------------------------------


def _format_before(rules: Any) -> str:
    names = tuple(getattr(rules, "before_code", ()) or getattr(rules, "before", ()) or ())
    friendly = {"meta-spec": "task clarity"}
    return ", ".join(friendly.get(str(name), str(name)) for name in names)


def _format_after(rules: Any) -> str:
    names = tuple(getattr(rules, "after_code", ()) or getattr(rules, "after", ()) or ())
    test_command = getattr(rules, "test_command", None)
    parts: list[str] = []
    for name in names:
        text = str(name)
        if text == "quality":
            parts.append(f"tests ({test_command})" if test_command else "tests")
        else:
            parts.append(text)
    return ", ".join(parts)


def _when_all_agree(rules: Any) -> str:
    text = str(getattr(rules, "when_all_agree", "") or "")
    if text.startswith("When the checks all agree, "):
        text = text.removeprefix("When the checks all agree, ")
    return text.rstrip(".")


def _handle_house_rules(screen: _Screen, step: Any, context: dict[str, Any]) -> None:
    current = memory.load_start()
    project = getattr(current, "project", None)
    if not project:
        return
    try:
        rules = project_step.describe_house_rules(project)
    except Exception as error:
        screen.print(str(error))
        return

    screen.print(f"  {'Before any code':<18}{_format_before(rules)}")
    screen.print(f"  {'After the code':<19}{_format_after(rules)}")
    screen.print(f"  {'When all agree':<18}{_when_all_agree(rules)}")
    warning = str(getattr(rules, "trust_warning", "") or "")
    if warning:
        screen.print(warning)
    answer = _ask("Continue? [y/N]: ").strip().lower()
    trusted = answer in ("y", "yes")
    try:
        result = project_step.set_up_house_rules(project, trusted=trusted)
    except Exception as error:
        screen.print(str(error))
        return
    sentence = str(getattr(result, "sentence", "") or "")
    if sentence:
        screen.print(sentence)
    if not trusted and not sentence:
        screen.print("Nothing was written: house rules need a yes to the trust question.")


# ---------------------------------------------------------------------------
# Step 5: First task
# ---------------------------------------------------------------------------


def _job_exists(project: Any, job_id: str | None) -> bool:
    if not project or not job_id:
        return False
    try:
        job_dir = Path(str(project)).expanduser() / ".snodo" / "jobs" / str(job_id)
        return job_dir.is_dir()
    except Exception:
        return False


def _job_task_words(project: Any, job_id: Any) -> str:
    if not project or not job_id:
        return ""
    try:
        path = Path(str(project)).expanduser() / ".snodo" / "jobs" / str(job_id) / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return ""
    description = data.get("description") if isinstance(data, dict) else None
    return description.strip() if isinstance(description, str) else ""


def _same_task_words(current: Any, project: Any, job_id: Any, context: dict[str, Any]) -> str:
    words = str(context.get("task_words") or _job_task_words(project, job_id)).strip()
    if not words:
        starter_id = getattr(current, "starter", None)
        if starter_id:
            try:
                words = str(starters.get_starter(str(starter_id)).first_task).strip()
            except Exception:
                words = ""
    return words


def _task_words_for(screen: _Screen, current: Any) -> str | None:
    words = ""
    starter_id = getattr(current, "starter", None)
    if starter_id:
        try:
            words = str(starters.get_starter(str(starter_id)).first_task)
        except Exception:
            words = ""
    if not words:
        screen.print("  What should the first task do?")
        words = _ask("Task: ").strip()
        if not words:
            return None
    while True:
        screen.print(f"  {words}")
        answer = _ask("Run this task? [Y/n]: ").strip()
        lower = answer.lower()
        if lower in ("", "y", "yes"):
            return words
        if lower in ("n", "no"):
            return None
        if lower in ("e", "edit"):
            changed = _ask("Task: ").strip()
            if changed:
                words = changed
            continue
        if answer:
            words = answer


def _handle_first_task(screen: _Screen, step: Any, context: dict[str, Any]) -> None:
    current = memory.load_start()
    project = getattr(current, "project", None)
    if not project:
        return
    fact = str(getattr(step, "fact", "") or "")
    job_id = getattr(current, "job", None)
    if job_id and ("still running" in fact or _job_exists(project, job_id)):
        screen.print(f"  First task job {job_id} is still running.")
        context["job_id"] = job_id
        context["task_words"] = _same_task_words(current, project, job_id, context)
        outcome = _wait_for_task(screen, project, str(job_id), context)
        if outcome is not None:
            context["outcome"] = outcome
        return

    words = _task_words_for(screen, current)
    if not words:
        return
    _start_and_wait(screen, project, words, context)


def _start_and_wait(screen: _Screen, project: Any, words: str, context: dict[str, Any]) -> Any | None:
    try:
        started = first_run.start_first_task(str(project), words)
    except KeyboardInterrupt:
        screen.print()
        screen.print("Cancelled before the task started.")
        context["interrupted"] = True
        return None
    except Exception as error:
        screen.print(f"The first task could not be started: {error}")
        return None
    ok = bool(getattr(started, "started", getattr(started, "ok", False)))
    if not ok:
        reason = getattr(started, "reason", "") or "The first task could not be started."
        screen.print(f"  {reason}")
        return None
    job_id = getattr(started, "job_id", None) or getattr(memory.load_start(), "job", None)
    if not job_id:
        screen.print("  The first task was started, but its job id was not saved.")
        return None
    job_id = str(job_id)
    context["job_id"] = job_id
    context["task_words"] = words
    context.pop("outcome", None)
    context.pop("outcome_job_id", None)
    screen.print(f"  Started job {job_id}")
    outcome = _wait_for_task(screen, project, job_id, context)
    if outcome is not None:
        context["outcome"] = outcome
    return outcome


def _show_sent_back(screen: _Screen, project: Any, job_id: str, context: dict[str, Any], try_number: int) -> None:
    outcome = context.get("outcome")
    if outcome is None or context.get("outcome_job_id") != str(job_id) or not getattr(outcome, "tries", None):
        outcome = _read_outcome(screen, project, job_id, context)
    rows = tuple(getattr(outcome, "tries", ()) or ()) if outcome is not None else ()
    row = next((item for item in rows if getattr(item, "number", None) == try_number), None)
    if row is None:
        return
    for check in tuple(getattr(row, "checks", ()) or ()):
        name = str(getattr(check, "name", "") or "check")
        said = str(getattr(check, "said", "") or "")
        if said:
            screen.print(f"! {name}: {said}")
        else:
            screen.print(f"! {name} said no")


def _read_outcome(screen: _Screen, project: Any, job_id: str, context: dict[str, Any]) -> Any | None:
    job_key = str(job_id)
    cached = context.get("outcome")
    same_job = context.get("outcome_job_id") == job_key
    if cached is not None and same_job and getattr(cached, "ended", False):
        return cached
    try:
        outcome = first_run.first_run_outcome(str(project), job_id)
    except Exception:
        return cached if same_job else None
    if outcome is not None:
        context["outcome"] = outcome
        context["outcome_job_id"] = job_key
    return outcome


def _wait_for_task(screen: _Screen, project: Any, job_id: str, context: dict[str, Any]) -> Any | None:
    shown_finished: set[str] = set()
    shown_try = 0
    try:
        while True:
            progress = first_run.first_run_progress(str(project), job_id)
            try_number = int(getattr(progress, "try_number", 1) or 1)
            if try_number > shown_try:
                if shown_try >= 1:
                    _show_sent_back(screen, project, job_id, context, shown_try)
                    label = "Second try" if try_number == 2 else str(getattr(progress, "try_label", f"Try {try_number}"))
                    screen.print(label)
                shown_try = try_number
                shown_finished = set()
            for stage in tuple(getattr(progress, "stages", ()) or ()):
                stage_id = str(getattr(stage, "id", "") or "")
                state = getattr(stage, "state", getattr(stage, "status", ""))
                if state not in (first_run.FINISHED, "finished"):
                    continue
                if stage_id in shown_finished:
                    continue
                shown_finished.add(stage_id)
                title = str(getattr(stage, "title", "") or "")
                fact = str(getattr(stage, "fact", "") or "")
                screen.print(f"✓ {title}" + (f"   {fact}" if fact else ""))
            if getattr(progress, "ended", False):
                break
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        screen.print()
        screen.print("The task is still running.")
        screen.print("  Look again: snodo start")
        screen.print(f"  Or watch the log: cd {_display_path(project)} && snodo logs {job_id} --watch")
        context["interrupted"] = True
        return None
    except Exception as error:
        screen.print(f"Could not read the task's progress: {error}")
        screen.print("  Look again: snodo start")
        return None
    return _read_outcome(screen, project, job_id, context)


# ---------------------------------------------------------------------------
# Step 6: What happened
# ---------------------------------------------------------------------------


def _print_checks(screen: _Screen, outcome: Any) -> bool:
    rows = tuple(getattr(outcome, "tries", ()) or ())
    had_checks = False
    for row in rows:
        checks = tuple(getattr(row, "checks", ()) or ())
        if not checks:
            continue
        had_checks = True
        for check in checks:
            name = str(getattr(check, "name", "") or "check")
            said = str(getattr(check, "said", "") or "")
            if said:
                screen.print(f"  ! {name}: {said}")
            else:
                screen.print(f"  ! {name} said no")
    return had_checks


def _render_what_happened_detail(screen: _Screen, outcome: Any) -> None:
    headline = str(getattr(outcome, "headline", "") or "The first task has ended.")
    screen.print(f"  {headline}")
    had_checks = _print_checks(screen, outcome)
    if getattr(outcome, "merged", False):
        target = getattr(outcome, "merged_into", None)
        if target:
            screen.print(f"  ✓ merged into {target}")
        else:
            screen.print("  ✓ merged")
        if not had_checks:
            screen.print("  ✓ every check passed at once")
    else:
        reason = str(getattr(outcome, "reason", "") or "")
        if reason and reason not in headline:
            screen.print(f"  ! {reason}")
        elif not had_checks:
            screen.print("  ! The work was not delivered.")


def _maybe_offer_second_task(screen: _Screen, context: dict[str, Any], outcome: Any) -> Any:
    if context.get("offered_second"):
        return outcome
    if not getattr(outcome, "merged", False):
        return outcome
    rows = tuple(getattr(outcome, "tries", ()) or ())
    if len(rows) > 1:
        return outcome
    if any(tuple(getattr(row, "checks", ()) or ()) for row in rows):
        return outcome
    current = memory.load_start()
    starter_id = getattr(current, "starter", None)
    if not starter_id:
        return outcome
    try:
        starter = starters.get_starter(str(starter_id))
    except Exception:
        return outcome
    second = getattr(starter, "second_task", None)
    if not second:
        return outcome
    decision = getattr(second, "against_decision", None) or getattr(starter, "second_task_against_decision", None)
    context["offered_second"] = True
    screen.print()
    screen.print("  Every check passed at once. Try a second task:")
    screen.print(f"    {second}")
    if decision:
        screen.print(f"  A check may say no, because this task goes against {decision}.")
    answer = _ask("Run this task? [Y/n]: ").strip().lower()
    if answer not in ("", "y", "yes"):
        return outcome
    project = getattr(current, "project", None)
    if not project:
        return outcome
    second_outcome = _start_and_wait(screen, project, str(second), context)
    return second_outcome if second_outcome is not None else outcome


def _ask_retry(screen: _Screen, context: dict[str, Any], current: Any, project: Any, job_id: Any) -> str | None:
    words = _same_task_words(current, project, job_id, context)
    screen.print("  Try again, or type another task.")
    answer = _ask("Try again? [Y/n]: ").strip()
    lower = answer.lower()
    if lower in ("n", "no"):
        return None
    if lower in ("", "y", "yes"):
        if not words:
            screen.print("  What should the task do?")
            return _ask("Task: ").strip() or None
        return words
    return answer


def _handle_what_happened(screen: _Screen, context: dict[str, Any]) -> None:
    current = memory.load_start()
    project = getattr(current, "project", None)
    job_id = context.get("job_id") or getattr(current, "job", None)
    if not project or not job_id:
        screen.print("  There is no first task outcome yet.")
        return
    outcome = _read_outcome(screen, project, str(job_id), context)
    if outcome is None:
        screen.print("  The first task outcome could not be read.")
        return
    _render_what_happened_detail(screen, outcome)
    offered = _maybe_offer_second_task(screen, context, outcome)
    if context.get("interrupted"):
        return
    if offered is not outcome and offered is not None:
        screen.print()
        _render_what_happened_detail(screen, offered)
        outcome = offered

    while _is_interactive() and not getattr(outcome, "merged", False):
        current = memory.load_start()
        project = getattr(current, "project", None) or project
        job_id = context.get("job_id") or getattr(current, "job", None) or job_id
        words = _ask_retry(screen, context, current, project, job_id)
        if words is None:
            screen.print("  To choose another project or task: snodo start --again")
            return
        new_outcome = _start_and_wait(screen, project, words, context)
        if context.get("interrupted"):
            return
        if new_outcome is None:
            break
        screen.print()
        _render_what_happened_detail(screen, new_outcome)
        outcome = new_outcome

    screen.print("Next step:")
    diff = getattr(outcome, "diff", None)
    see_change = str(getattr(diff, "command", "") or "") if diff is not None else ""
    if see_change:
        screen.print(f"  {'See the change':<19}{see_change}")
    screen.print(f"  {'Browse the run':<19}snodo dashboard --web")
    screen.print(f"  {'Use your own code':<19}cd into it, then snodo start")


_HANDLERS = {
    "model_access": _handle_model_access,
    "models": _handle_models,
    "project": _handle_project,
    "house_rules": _handle_house_rules,
    "first_task": _handle_first_task,
}
