"""The last two getting-started steps: Your agent and Watch it work.

The screen only asks and shows.  Connecting an agent is done by
``snodo.start.agent_step`` after the person says yes, and the dashboard is
the local server from ``snodo.web.app``.  Nothing in this module runs a task.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from snodo.start import agent_step, memory, models_step

__all__ = [
    "CLOUD_APP_URL",
    "CLOUD_CONNECT_QUESTION",
    "CLOUD_DATA_LINE",
    "CLOUD_DISABLE_LINE",
    "CLOUD_NEW_RUNS_LINE",
    "CLOUD_OFFER_LINE",
    "CLOUD_ON_LINE",
    "CLOUD_OPTIONAL_LINE",
    "CLOUD_SIGN_IN_LINE",
    "NOW_LABEL",
    "NOW_PAGE",
    "PROTOCOL_LABEL",
    "PROTOCOL_PAGE",
    "SECOND_TASK_SENTENCE",
    "handle_watch",
    "handle_your_agent",
    "offer_snodo_cloud",
    "running_tasks",
    "show_agent_text",
    "show_instructions",
]

SECOND_TASK_SENTENCE = (
    "Then try this one. It goes against a written decision of the project, "
    "so a check should say no."
)
NOW_PAGE = "#/now"
PROTOCOL_PAGE = "#/protocol"
NOW_LABEL = "the work, as it happens"
PROTOCOL_LABEL = "the house rules: each check, and what it does to a task"

CLOUD_APP_URL = "https://app.snodo.dev/"
CLOUD_OFFER_LINE = (
    "Optional: create a free account and follow your runs from snodo cloud, "
    f"and much more: {CLOUD_APP_URL}"
)
CLOUD_DATA_LINE = (
    "When connected, records of your tasks and checks are sent, and your code "
    "is not sent except where an answer quotes it."
)
CLOUD_CONNECT_QUESTION = "Connect this computer now? [y/N]: "
CLOUD_SIGN_IN_LINE = (
    "Sign in with GitHub or Google. The first time, this creates your free account."
)
CLOUD_NEW_RUNS_LINE = f"Your new runs appear at {CLOUD_APP_URL}."
CLOUD_DISABLE_LINE = "Turn it off with: `snodo config set cloud.sync_enabled false`"
CLOUD_ON_LINE = f"snodo cloud is on: new runs appear at {CLOUD_APP_URL}"
CLOUD_OPTIONAL_LINE = "snodo cloud is optional: `snodo cloud login`"
CLOUD_SIGNED_IN_LINE = "Signed in to snodo cloud."
CLOUD_CANCELLED_LINE = "Sign-in was cancelled."
CLOUD_FAILED_LINE = "Sign-in did not complete."

#: Statuses that mean a recorded job or task is no longer running.
_TERMINAL_STATUSES = {
    "blocked",
    "cancelled",
    "complete",
    "completed",
    "done",
    "failed",
    "unmerged",
}


def find_agents(project: str | Path) -> list[Any]:
    """Return the agents found on this computer for *project*."""
    return list(agent_step.find_agents(project) or [])


def connect_agents(project: str | Path, names: list[str]) -> Any:
    """Connect the named agents to *project*, using the existing installer."""
    return agent_step.connect_agents(project, names)


def sign_in(*args: Any, **kwargs: Any) -> Any:
    """Sign in through the models step, resolving the implementation here."""
    return models_step.sign_in(*args, **kwargs)


def agent_text(project: str | Path) -> Any:
    """Return the words to say to the agent for *project*."""
    return agent_step.agent_text(project)


def second_agent_text(project: str | Path) -> Any:
    """Return the second task text for a starter project, when there is one."""
    return agent_step.second_agent_text(project)


def known_agent_names() -> list[str]:
    """Return the names of the agents that snodo knows how to connect."""
    try:
        return [str(target.name) for target in agent_step.installer.known_client_targets()]
    except Exception:
        return []


def resolve_explicit_projects(folders: list[str | Path]) -> list[Any]:
    """Resolve exact project folders for the local dashboard."""
    from snodo.web.projects import resolve_explicit_projects as resolve

    return resolve(folders)


def serve(projects: list[Any], **kwargs: Any) -> None:
    """Start the local dashboard, resolving the implementation at call time."""
    from snodo.web.app import serve as app_serve

    return app_serve(projects, **kwargs)


def _print(screen: Any, text: str = "") -> None:
    if screen is None:
        print(text)
        return
    screen.print(text)


def _print_verbatim(screen: Any, text: str = "") -> None:
    """Print copied words without wrapping or putting a mark in front."""
    raw = getattr(screen, "print_raw", None)
    if callable(raw):
        raw(text)
        return
    _print(screen, text)


def _ask(screen: Any, prompt: str) -> str:
    if screen is not None and hasattr(screen, "prompt"):
        try:
            return str(screen.prompt(prompt) or "")
        except EOFError:
            return ""
    try:
        return str(input(prompt) or "")
    except EOFError:
        return ""


def _agent_name(agent: Any) -> str:
    return str(getattr(agent, "name", "") or "")


def _has_entry(agent: Any) -> bool:
    return bool(getattr(agent, "has_entry", False))


def _start_command(agent: Any) -> str | None:
    command = getattr(agent, "start_command", None)
    return str(command) if command else None


def _folder_text(project: str | Path) -> str:
    return str(Path(str(project)).expanduser())


def _show_open_agent(screen: Any, project: str | Path, agents: list[Any]) -> None:
    folder = _folder_text(project)
    connected = [agent for agent in agents if _has_entry(agent)]
    chosen = connected or list(agents)
    if not chosen:
        _print(screen, f"Open your agent in the project folder: {folder}")
        return
    for agent in chosen:
        name = _agent_name(agent) or "your agent"
        command = _start_command(agent)
        if command:
            _print(screen, f"Open {name} in the project folder:")
            _print(screen, f"  cd {folder} && {command}")
        else:
            _print(screen, f"Open {name} in the project folder: {folder}")


def _show_texts(screen: Any, project: str | Path) -> None:
    text = agent_text(project)
    if text:
        _print(screen, "Say this to your agent:")
        _print_verbatim(screen, str(text))
        _print(screen)
    second = second_agent_text(project)
    if second:
        _print(screen, SECOND_TASK_SENTENCE)
        _print(screen)
        _print_verbatim(screen, str(second))
        _print(screen)


def show_instructions(
    screen: Any,
    project: str | Path,
    agents: list[Any] | None = None,
) -> None:
    """Show how to open the agent in the project and what to say to it."""
    _show_open_agent(screen, project, list(agents or []))
    _print(screen)
    _show_texts(screen, project)


def show_agent_text(screen: Any, step: Any = None, context: dict[str, Any] | None = None) -> None:
    """Show the words for the agent again when the step was done before."""
    current = memory.load_start()
    project = current.project
    if not project:
        return
    try:
        agents = find_agents(project)
    except Exception:
        agents = []
    show_instructions(screen, project, agents)


def handle_your_agent(
    screen: Any,
    step: Any = None,
    context: dict[str, Any] | None = None,
) -> None:
    """Ask once, connect the found agents, and show the words for the agent."""
    context = {} if context is None else context
    current = memory.load_start()
    project = current.project
    if not project:
        return
    try:
        agents = find_agents(project)
    except Exception as error:
        _print(screen, f"The agents on this computer could not be read: {error}")
        agents = []

    if not agents:
        _print(screen, "No agent was found on this computer.")
        names = known_agent_names()
        if names:
            _print(screen, "Snodo can connect: " + ", ".join(names) + ".")
        _print(screen, "`snodo install` connects one later.")
        _print(screen)
        show_instructions(screen, project, [])
        context["handover_continues"] = True
        return

    _print(screen, "Agents found on this computer:")
    for agent in agents:
        state = (
            "already has an entry for this project"
            if _has_entry(agent)
            else "has no entry for this project yet"
        )
        _print(screen, f"  {_agent_name(agent)}   {state}")

    answer = _ask(screen, "Connect these agents? [Y/n]: ").strip().lower()
    if answer in ("", "y", "yes"):
        try:
            result = connect_agents(project, [_agent_name(agent) for agent in agents])
        except Exception as error:
            _print(screen, f"The agents could not be connected: {error}")
            result = None
        if result is not None:
            for item in list(getattr(result, "agents", ()) or ()):
                name = _agent_name(item)
                if getattr(item, "connected", False):
                    status = "connected"
                elif getattr(item, "connected_before", False):
                    status = "already connected"
                else:
                    path = getattr(item, "config_path", "")
                    _print(screen, f"  ! {name}   left alone, its config could not be read: {path}")
                    continue
                restart = "   start again" if getattr(item, "needs_restart", False) else ""
                _print(screen, f"  \u2713 {name}   {status}{restart}")
            restart_names = tuple(getattr(result, "restart", ()) or ())
            if restart_names:
                _print(screen, "Start again: " + ", ".join(str(name) for name in restart_names))
    else:
        _print(screen, "No agent was connected.")
        _print(screen, "`snodo install` connects one later.")

    _print(screen)
    context["handover_continues"] = True
    show_instructions(screen, project, agents)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _running_in(directory: Path) -> list[str]:
    found: list[str] = []
    try:
        children = sorted(directory.iterdir())
    except OSError:
        return found
    for child in children:
        if not child.is_dir():
            continue
        state = _read_json(child / "state.json")
        if state is None:
            continue
        status = state.get("status")
        if not isinstance(status, str) or not status.strip():
            continue
        if status.strip().lower() not in _TERMINAL_STATUSES:
            found.append(child.name)
    return found


def running_tasks(project: str | Path) -> tuple[str, ...]:
    """Return the ids of jobs or tasks in *project* that are still running."""
    snodo = Path(str(project)).expanduser() / ".snodo"
    return tuple(_running_in(snodo / "jobs") + _running_in(snodo / "tasks"))


def _show_ssh_tunnel(screen: Any, address: str) -> bool:
    """Show the ssh tunnel hint in an ssh session and say whether it was shown."""
    from snodo.web.app import DASHBOARD_PORT_START, in_ssh_session, ssh_tunnel_lines

    if not in_ssh_session():
        return False
    port = urlsplit(str(address)).port or DASHBOARD_PORT_START
    notice, command = ssh_tunnel_lines(port)
    _print(screen, notice)
    _print_verbatim(screen, command)
    return True


def _cloud_sync_is_on() -> bool:
    """Read whether cloud sync is already enabled, without contacting anything."""
    try:
        from snodo.config import ConfigManager

        config = ConfigManager().load()
    except Exception:
        return False
    cloud = config.get("cloud") if isinstance(config, dict) else None
    return isinstance(cloud, dict) and cloud.get("sync_enabled") is True


def _remember_cloud_declined() -> None:
    try:
        current = memory.load_start()
        memory.save_start(replace(current, cloud_offer_declined=True))
    except Exception:
        return


def _show_sign_in_line(screen: Any, line: str) -> None:
    """Show only interactive sign-in lines, never a status with an account."""
    text = str(line or "")
    lowered = text.strip().lower()
    if not lowered:
        return
    if (
        "signed in" in lowered
        or lowered.startswith("cloud sign-in")
        or lowered.startswith("reason:")
        or lowered.startswith("oauth is now")
        or lowered.startswith("audit sync enabled")
    ):
        return
    safe = models_step._sign_in_line(text)
    _print(screen, safe)


def _sign_in_result_line(result: Any) -> str:
    if result is True or bool(getattr(result, "ok", False)):
        return CLOUD_SIGNED_IN_LINE
    if bool(getattr(result, "signed_in", False)):
        return CLOUD_SIGNED_IN_LINE
    if bool(getattr(result, "cancelled", False)):
        return CLOUD_CANCELLED_LINE
    return CLOUD_FAILED_LINE


def offer_snodo_cloud(screen: Any) -> None:
    """Offer snodo cloud once, remember a no, and never stop the guide."""
    if _cloud_sync_is_on():
        _print(screen, CLOUD_ON_LINE)
        return
    current = memory.load_start()
    if current.cloud_offer_declined:
        _print(screen, CLOUD_OPTIONAL_LINE)
        return
    _print(screen, CLOUD_OFFER_LINE)
    _print(screen, CLOUD_DATA_LINE)
    answer = _ask(screen, CLOUD_CONNECT_QUESTION).strip().lower()
    if answer not in ("y", "yes"):
        _remember_cloud_declined()
        return
    _print(screen, CLOUD_SIGN_IN_LINE)
    try:
        result = sign_in(on_line=lambda line: _show_sign_in_line(screen, line))
    except KeyboardInterrupt:
        _print(screen, CLOUD_CANCELLED_LINE)
        return
    except Exception:
        _print(screen, CLOUD_FAILED_LINE)
        return
    line = _sign_in_result_line(result)
    _print(screen, line)
    if line == CLOUD_SIGNED_IN_LINE:
        _print(screen, CLOUD_NEW_RUNS_LINE)
        _print(screen, CLOUD_DISABLE_LINE)


def handle_watch(
    screen: Any,
    step: Any = None,
    context: dict[str, Any] | None = None,
) -> None:
    """Start the local dashboard for this project alone with both addresses."""
    context = {} if context is None else context
    current = memory.load_start()
    project = current.project
    if not project:
        return
    folder = _folder_text(project)
    try:
        projects = resolve_explicit_projects([folder])
    except Exception as error:
        _print(screen, f"The dashboard could not be started: {error}")
        return

    offer_snodo_cloud(screen)
    _print(screen, f"The dashboard opens for this project alone: {folder}")
    _print(screen, f"Open it again with: snodo dashboard --web --projects {folder}")
    _print(screen, "It runs until Ctrl-C.")

    def on_ready(address: str) -> None:
        context["dashboard_address"] = address
        base = str(address).rstrip("/") + "/"
        _print_verbatim(screen, f"  {base}{NOW_PAGE}   {NOW_LABEL}")
        _print_verbatim(screen, f"  {base}{PROTOCOL_PAGE}   {PROTOCOL_LABEL}")
        if _show_ssh_tunnel(screen, address):
            setattr(on_ready, "handles_remote_hint", True)

    interrupted = False
    try:
        serve(projects, on_ready=on_ready, page=NOW_PAGE)
    except KeyboardInterrupt:
        interrupted = True
    except Exception as error:
        _print(screen, f"The dashboard could not be started: {error}")
        return

    if interrupted:
        _print(screen)
        _print(screen, "The dashboard stopped.")
    if running_tasks(project):
        _print(screen, "Your agent's tasks are still running; they go on.")
    if interrupted:
        context["interrupted"] = True
        context["exit_code"] = 130
